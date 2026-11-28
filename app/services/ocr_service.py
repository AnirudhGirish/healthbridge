"""
Medical report text extraction and the analysis pipeline.

  digital PDF page  -> PyMuPDF text layer
  scanned PDF page  -> rendered at 300 dpi -> OpenCV/Pillow preprocessing -> Tesseract
  JPG / PNG         -> OpenCV/Pillow preprocessing -> Tesseract
  (optional)        -> Gemini vision, only when the patient opts in for that upload

Pipeline for an upload (all in memory - nothing is stored until the document
has passed validation):

  validate_upload -> analyse_document (extract -> validate medical -> classify ->
  category parser -> patient name / report date) -> storage_service.put -> DB row

OCR is never assumed to be correct: every word keeps Tesseract's confidence,
low-confidence rows are marked, and a status (LOW / IN RANGE / HIGH) is only
given when the value and the reference range were read from the same row.
"""
import io
import os
import re
import uuid

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24.3
except ImportError:  # older PyMuPDF
    import fitz
# The local OCR engine is optional: on serverless hosts (Vercel) it cannot be installed and
# scanned pages are read by Gemini vision instead. Digital PDFs never need it.
try:
    import cv2
    import numpy as np
    import pytesseract
except ImportError:  # pragma: no cover - exercised on deployments without the OCR stack
    cv2 = np = pytesseract = None
from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

from ..extensions import db
from ..models import OCRExtractionResult, utcnow
from . import storage_service as storage
from .parsers import lab
from .parsers.common import extract_patient_name, extract_report_date, parse_date_text, plausible
from .parsers.discharge import parse_discharge
from .parsers.imaging import parse_imaging
from .parsers.prescription import parse_prescription

# Re-exported for callers/tests that import them from here.
compute_flag = lab.compute_flag
parse_range = lab.parse_range
parse_lab_line = lab.parse_lab_line
parse_lab_values = lab.parse_lab_values
parse_urine_line = lab.parse_urine_line

SIX_CATEGORIES = ("Blood Test", "Urine Test", "Imaging", "Radiology", "Prescription", "Discharge Summary")
MAGIC = [(b"%PDF-", "application/pdf", ("pdf",)),
         (b"\xff\xd8\xff", "image/jpeg", ("jpg", "jpeg")),
         (b"\x89PNG\r\n\x1a\n", "image/png", ("png",))]
NAME_CONFIDENCE = 85    # OCR confidence needed before a scanned patient name is shown as confirmed
MIN_DIGITAL_CHARS = 25  # a PDF page with fewer text-layer characters is treated as a scan
MAX_PIXELS = 60_000_000  # refuse decompression bombs
NOT_MEDICAL_MESSAGE = ("This file does not appear to be a valid medical document. "
                       "Please upload a medical report, prescription, imaging report, or discharge summary.")
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class UploadError(Exception):
    pass


class OCRUnavailable(Exception):
    pass


# --------------------------------------------------------------------------- upload validation
def validate_upload(file_storage):
    """Check extension, size, real signature and that the file opens. Returns (bytes, meta)."""
    cfg = current_app.config
    original = os.path.basename((file_storage.filename or "").replace("\\", "/")).strip()
    if not original:
        raise UploadError("No file was selected.")
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in cfg["ALLOWED_EXTENSIONS"]:
        raise UploadError("Unsupported file type. Please upload a PDF, JPG, JPEG or PNG file.")
    data = file_storage.read(cfg["MAX_UPLOAD_MB"] * 1024 * 1024 + 1)
    if not data:
        raise UploadError("The uploaded file is empty.")
    if len(data) > cfg["MAX_UPLOAD_MB"] * 1024 * 1024:
        raise UploadError(f"File is too large. The limit is {cfg['MAX_UPLOAD_MB']} MB.")
    mime = next((m for sig, m, exts in MAGIC if data.startswith(sig) and ext in exts), None)
    if mime is None:
        raise UploadError("The file content does not match its extension. Please upload a genuine PDF, JPG or PNG.")
    pages = 1
    try:
        if mime == "application/pdf":
            with fitz.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise UploadError("Password-protected PDFs cannot be processed. Please upload an unlocked copy.")
                pages = doc.page_count
                if pages == 0:
                    raise UploadError("The PDF has no pages.")
        else:
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > MAX_PIXELS:
                    raise UploadError("The image resolution is too large to process.")
                img.verify()
    except UploadError:
        raise
    except Exception:  # noqa: BLE001 - any parser error means the file is unusable
        raise UploadError("The file appears to be corrupted and could not be opened.")
    meta = {"original_filename": original[:255], "mime_type": mime, "file_size": len(data), "page_count": pages,
            "ext": "jpg" if ext == "jpeg" else ext}
    return data, meta


# --------------------------------------------------------------------------- storage helpers
def new_stored_name(ext):
    return f"{uuid.uuid4().hex}.{ext}"


def report_key(report):
    return f"{report.user_id}/{report.stored_filename}"


def report_path(report):
    """Local-disk path of a report stored with the local backend."""
    return os.path.join(current_app.config["UPLOAD_FOLDER"], str(report.user_id), report.stored_filename)


def load_file(report):
    return storage.get(report_key(report), report.storage_backend or "local")


def delete_file(report):
    storage.delete(report_key(report), report.storage_backend or "local")


# --------------------------------------------------------------------------- OCR
def local_ocr_enabled():
    return pytesseract is not None and current_app.config.get("OCR_ENGINE", "auto") != "ai"


def _configure_tesseract():
    if not local_ocr_enabled():
        raise OCRUnavailable("This server has no local OCR engine for scanned pages.")
    cmd = current_app.config.get("TESSERACT_CMD")
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    try:
        pytesseract.get_tesseract_version()
    except Exception:  # noqa: BLE001
        raise OCRUnavailable("Tesseract OCR is not installed or TESSERACT_CMD is wrong, so scanned documents "
                             "cannot be read right now.")


def preprocess(pil_image, binarise=True):
    """Grayscale -> upscale small images -> denoise -> (adaptive) threshold."""
    img = ImageOps.exif_transpose(pil_image).convert("RGB")
    gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if w < 1600:
        scale = min(3.0, 1600 / w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    elif max(h, w) > 4500:
        scale = 4500 / max(h, w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.medianBlur(gray, 3)
    if binarise:
        gray = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 35, 15)
    return Image.fromarray(gray)


def _tesseract_lines(image):
    data = pytesseract.image_to_data(image, lang=current_app.config["OCR_LANG"], config="--oem 3 --psm 6",
                                     output_type=pytesseract.Output.DICT, timeout=120)
    lines, order = {}, []
    for i, word in enumerate(data["text"]):
        word = word.strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append((word, conf))
    return [lines[k] for k in order]


def ocr_image(pil_image):
    """Return list of lines; each line is a list of (word, confidence). Tries two preprocessing variants."""
    best, best_score = [], -1.0
    for binarise in (True, False):
        lines = _tesseract_lines(preprocess(pil_image, binarise))
        confs = [c for line in lines for _, c in line]
        score = (sum(confs) / len(confs)) * min(1, len(confs) / 5) if confs else 0
        if score > best_score:
            best, best_score = lines, score
        if confs and sum(confs) / len(confs) >= 80:
            break
    return best


def _rows_from_page(page):
    """Group text-layer words that share a baseline into rows (for tabular lab reports)."""
    rows = {}
    for x0, y0, x1, y1, word, *_ in page.get_text("words"):
        rows.setdefault(round((y0 + y1) / 2 / 4), []).append((x0, word))
    return [" ".join(w for _, w in sorted(ws)) for _, ws in sorted(rows.items()) if len(ws) > 1]


def extract_bytes(data, mime):
    """Return dict(text, method, lines=[(text, conf|None) | (None, None) pass marker], mean_conf, low_words, pages)."""
    threshold = current_app.config["OCR_LOW_CONFIDENCE"]
    out_lines, confs, low_words, methods, page_texts = [], [], [], set(), []
    missing_ocr = 0

    def add_ocr(pil):
        _configure_tesseract()
        chunk = []
        out_lines.append((None, None))
        for words in ocr_image(pil):
            text = " ".join(w for w, _ in words)
            cs = sorted(c for _, c in words)
            confs.extend(cs)
            low_words.extend({"text": w, "confidence": round(c)} for w, c in words if c < threshold)
            out_lines.append((text, cs[len(cs) // 2]))  # median word confidence for the row
            chunk.append(text)
        methods.add("ocr")
        return "\n".join(chunk)

    if mime == "application/pdf":
        with fitz.open(stream=data, filetype="pdf") as doc:
            pages = doc.page_count
            for index, page in enumerate(doc):
                if index >= current_app.config["OCR_MAX_PAGES"]:
                    page_texts.append(f"[Pages after {index} were not processed – page limit reached]")
                    break
                text = page.get_text("text").strip()
                if len(re.sub(r"\s", "", text)) >= MIN_DIGITAL_CHARS:
                    methods.add("digital_text")
                    out_lines.append((None, None))
                    out_lines.extend((line.strip(), None) for line in text.splitlines() if line.strip())
                    out_lines.append((None, None))  # second pass: reconstructed table rows
                    out_lines.extend((row, None) for row in _rows_from_page(page))
                    page_texts.append(text)
                else:
                    pix = page.get_pixmap(dpi=300, alpha=False)
                    try:
                        page_texts.append(add_ocr(Image.frombytes("RGB", (pix.width, pix.height), pix.samples)))
                    except OCRUnavailable:
                        missing_ocr += 1
    else:
        pages = 1
        try:
            pil = Image.open(io.BytesIO(data))
            pil.load()
        except (UnidentifiedImageError, OSError):
            raise UploadError("The image could not be opened.")
        page_texts.append(add_ocr(pil))

    text = "\n\n".join(t for t in page_texts if t).strip()
    if missing_ocr and not text:
        raise OCRUnavailable("This server has no local OCR engine for scanned pages.")
    method = "mixed" if len(methods) > 1 else (methods.pop() if methods else "ocr")
    return {"text": text, "method": method, "lines": out_lines, "pages": pages, "ocr_missing_pages": missing_ocr,
            "mean_conf": round(sum(confs) / len(confs), 1) if confs else None, "low_words": low_words[:300]}


# --------------------------------------------------------------------------- category parsing
def parse_for_category(category, text, lines, threshold):
    """-> (results rows, structured dict)"""
    if category in ("Blood Test", "Urine Test"):
        results = lab.parse_lab_report(lines, threshold, category)
        return results, {"category": category, "summary": lab.summarize(results)}
    if category == "Prescription":
        return [], parse_prescription(text, lines, threshold)
    if category in ("Imaging", "Radiology"):
        return [], parse_imaging(text, category)
    if category == "Discharge Summary":
        return [], parse_discharge(text, lines, threshold)
    return [], {"category": "Other", "fields": {}}


def _merge_ai(analysis, ai):
    """Fill gaps from the AI reading. Never overwrites what OCR read."""
    structured = analysis["structured"] or {}
    if analysis["patient_name"] and ai["patient_name"] and \
            _normal(analysis["patient_name"]) != _normal(ai["patient_name"]):
        # OCR and AI disagree: keep what OCR read, show both, and require confirmation
        analysis["name_needs_review"] = True
        analysis["name_source"] = "conflict"
        analysis["name_alternative"] = ai["patient_name"]
    if not analysis["patient_name"] and ai["patient_name"]:
        analysis["patient_name"], analysis["name_needs_review"] = ai["patient_name"], True
        analysis["name_source"] = "ai"
    if not analysis["report_date_text"] and ai["report_date"]:
        d = parse_date_text(ai["report_date"])
        analysis["report_date"], analysis["report_date_text"] = (d if plausible(d) else None), ai["report_date"]
    if analysis["category"] in ("Blood Test", "Urine Test") and not analysis["results"] and ai["tests"]:
        for t in ai["tests"]:
            t.update(section=analysis["category"], confidence=None, low_confidence=False, source="ai",
                     flag=compute_flag(t["value"], t["unit"], t["reference_range"]))
            t["review_reason"] = "read by AI from the image – verify against the original" + (
                "" if t["flag"] else "; no reference range read – status cannot be determined")
        analysis["results"] = ai["tests"]
        structured["summary"] = lab.summarize(analysis["results"])
    if analysis["category"] in ("Prescription", "Discharge Summary") and ai["medicines"]:
        if not structured.get("medicines"):
            structured["medicines"] = ai["medicines"]
        elif any(m.get("needs_verification") or m.get("missing") for m in structured["medicines"]):
            structured["ai_medicines"] = ai["medicines"]   # shown side by side for comparison, never merged
    fields = structured.setdefault("fields", {})
    for key, value in ai["fields"].items():
        if key not in fields:
            fields[key] = value
            structured.setdefault("ai_fields", []).append(key)
    for key, value in (("doctor", ai["doctor_name"]), ("hospital_name", ai["hospital_name"])):
        if value and key not in fields:
            fields[key] = value
            structured.setdefault("ai_fields", []).append(key)
    analysis["structured"] = structured
    analysis["ai_assisted"] = True


def _normal(name):
    return re.sub(r"[^a-z]", "", (name or "").lower())


AI_REASON_NOTES = {
    "requested": "Read with AI as you asked. AI-read items are marked – check them against the original.",
    "no_local_ocr": "This document was read by AI (Google Gemini) because it is a scan. AI-read items are marked – check them against the original.",
    "low_confidence": "The scan was hard to read, so AI (Google Gemini) also read it. AI-read items are marked – check them against the original.",
}


def _review_notes(a):
    notes = []
    if a.get("ai_reason"):
        notes.append(AI_REASON_NOTES[a["ai_reason"]])
    if a["category"] == "Other":
        notes.append("The report type could not be determined confidently – please choose the correct category.")
    if not a["patient_name"]:
        notes.append("Patient name could not be read from the document – please verify.")
    elif a.get("name_source") == "ai":
        notes.append("Patient name was read by AI – please verify it against the original.")
    elif a.get("name_source") == "conflict":
        notes.append(f"OCR read the patient name as '{a['patient_name']}' but AI read '{a['name_alternative']}' – "
                     "please confirm the correct name.")
    elif a.get("name_source") == "ocr_low":
        notes.append("Patient name was hard to read – please confirm it matches the original.")
    if not a["report_date"]:
        notes.append("Report date could not be read" + (f" (printed as '{a['report_date_text']}')" if a["report_date_text"] else "") + ".")
    pending = [r for r in a["results"] if r.get("flag") is None]
    if pending:
        notes.append(f"{len(pending)} value{'s need' if len(pending) != 1 else ' needs'} review before a status can be given.")
    meds = (a["structured"] or {}).get("medicines") or []
    unclear = [m for m in meds if m.get("needs_verification")]
    if unclear:
        notes.append(f"{len(unclear)} medicine line{'s' if len(unclear) != 1 else ''} could not be read confidently – verify manually.")
    if a["category"] in ("Blood Test", "Urine Test") and not a["results"]:
        notes.append("No test values could be read – add them manually or rescan a clearer copy.")
    if a["category"] in ("Prescription",) and not meds:
        notes.append("No medicine lines could be read – please check the original.")
    return notes


def analyse_document(data, mime, category=None, use_ai=False):
    """Run the full pipeline in memory. Never raises.

    status: completed | rejected (not medical) | no_text | unavailable (OCR engine missing) | failed
    """
    from . import ai_document_service, classification_service

    threshold = current_app.config["OCR_LOW_CONFIDENCE"]
    a = {"status": "failed", "error": None, "text": "", "method": None, "mean_conf": None, "low_words": [],
         "pages": 1, "category": category if category in SIX_CATEGORIES else "Other", "category_confidence": None,
         "also_contains": [], "patient_name": None, "name_needs_review": True, "report_date": None,
         "report_date_text": None, "results": [], "structured": None, "review_notes": [], "ai_assisted": False,
         "ai_error": None, "lines": []}
    ocr_unavailable, missing_pages = None, 0
    try:
        out = extract_bytes(data, mime)
        a.update(text=out["text"], method=out["method"], mean_conf=out["mean_conf"], low_words=out["low_words"],
                 pages=out["pages"], lines=out["lines"])
        missing_pages = out.get("ocr_missing_pages", 0)
    except OCRUnavailable as exc:
        ocr_unavailable = str(exc)
    except UploadError as exc:
        a["error"] = str(exc)
        return a
    except Exception:  # noqa: BLE001
        current_app.logger.exception("Text extraction failed")
        a["error"] = "The document could not be processed. Please try again or upload a clearer copy."
        return a

    # ---- when to ask Gemini to read the document as well
    #   * the user ticked "Use AI to read this document"
    #   * this server has no local OCR engine for the scanned pages (Vercel)
    #   * local OCR was not confident, or found no text at all (AUTO: AI_AUTO_READ)
    text = a["text"]
    weak = a["method"] in ("ocr", "mixed") and (a["mean_conf"] is None or a["mean_conf"] < current_app.config["AI_ESCALATE_CONFIDENCE"])
    reason = None
    if use_ai:
        reason = "requested"
    elif ocr_unavailable or missing_pages:
        reason = "no_local_ocr"
    elif current_app.config.get("AI_AUTO_READ", True) and (weak or not text):
        reason = "low_confidence"
    ai = None
    if reason and ai_document_service.available():
        try:
            ai = ai_document_service.read_document(data, mime)
        except Exception as exc:  # noqa: BLE001 - AI must never break an upload
            current_app.logger.warning("AI document reading failed: %s", exc)
            a["ai_error"] = "AI reading was unavailable for this document, so only local reading was used."
    a["ai_reason"] = reason if ai else None

    is_medical, reject_reason = classification_service.is_medical_document(text) if text else (False, "")
    ai_vouches = bool(ai and ai["is_medical"] and ai["document_type"] and (ai["tests"] or ai["medicines"] or ai["fields"] or ai["transcript"]))
    a["ai_text"] = False
    if ai and ai["transcript"] and (not text or (not is_medical and ai_vouches)):
        # Gemini read what local OCR could not: run the transcription through the same validation and
        # parsers, and mark everything as AI-read so the user verifies it.
        text = ai["transcript"]
        ai_medical, _ = classification_service.is_medical_document(text)
        is_medical = ai_medical or ai_vouches
        a.update(text=text, method="ai", mean_conf=None, low_words=[],
                 lines=[(line.strip(), None) for line in text.splitlines() if line.strip()])
        a["ai_text"] = True
    if not is_medical and not ai_vouches:
        if ocr_unavailable and not ai:
            a["status"] = "unavailable"
            a["error"] = (ocr_unavailable + (" AI reading is not configured either." if not ai_document_service.available()
                                             else " AI reading failed for this file."))
        elif not text:
            a["status"] = "no_text"
            a["error"] = ("No readable text was found. The scan may be blank, too blurry or too low in resolution. "
                          "Try a clearer, well-lit, straight photo or a higher-quality scan.")
        else:
            a["status"], a["error"] = "rejected", reject_reason
        return a

    # ---- category
    if category not in SIX_CATEGORIES:
        if is_medical:
            c = classification_service.classify_document(text)
            a["category"], a["category_confidence"], a["also_contains"] = c["category"], c["confidence"], c.get("also_contains", [])
        if a["category"] == "Other" and ai and ai["document_type"]:
            a["category"], a["category_confidence"] = ai["document_type"], 0.5  # AI suggestion, shown as such

    # ---- parse
    a["results"], a["structured"] = parse_for_category(a["category"], text, a["lines"], threshold)
    a["patient_name"], a["name_needs_review"] = extract_patient_name(text)
    if a["patient_name"] and a["method"] in ("ocr", "mixed"):
        conf = next((c for t, c in a["lines"] if t and a["patient_name"] in t), None)
        if conf is not None and conf < NAME_CONFIDENCE:
            a["name_needs_review"] = True
            a["name_source"] = "ocr_low"
    prefer = r"(?:dod|date\s*of\s*discharge|discharge\s*date)" if a["category"] == "Discharge Summary" else None
    a["report_date"], a["report_date_text"] = extract_report_date(text, prefer=prefer)
    if a["ai_text"]:
        for r in a["results"]:
            r["source"] = "ai"
            r["review_reason"] = "read by AI from the image – verify against the original" + (
                "" if r.get("flag") else "; " + (r.get("review_reason") or "status could not be determined"))
        for m in (a["structured"] or {}).get("medicines", []):
            m["source"], m["needs_verification"] = "ai", True
        if a["patient_name"]:
            a["name_needs_review"], a["name_source"] = True, "ai"
        a["ai_assisted"] = True
    if ai:
        _merge_ai(a, ai)
    if a["also_contains"]:
        a["structured"]["also_contains"] = a["also_contains"]
    a["review_notes"] = _review_notes(a)
    a["status"] = "completed"
    return a


def apply_analysis(report, a):
    """Copy a completed analysis onto a MedicalReport (caller commits)."""
    report.extracted_text = a["text"]
    report.corrected_text = None
    report.is_verified = False
    report.ocr_method = a["method"] or ("ai" if a["ai_assisted"] else None)
    report.mean_confidence = a["mean_conf"]
    report.low_confidence_words = a["low_words"]
    report.page_count = a["pages"]
    report.category = a["category"]
    report.category_confidence = a["category_confidence"]
    report.patient_name = a["patient_name"]
    report.name_needs_review = a["name_needs_review"]
    report.report_date, report.report_date_text = a["report_date"], a["report_date_text"]
    report.structured_data = a["structured"]
    report.review_notes = a["review_notes"]
    report.ai_assisted = a["ai_assisted"]
    report.ocr_status, report.ocr_error = "completed", a.get("ai_error")
    report.processed_at = utcnow()
    _store_results(report, a["results"])


def _store_results(report, items):
    report.results.clear()
    db.session.flush()
    for pos, item in enumerate(items):
        report.results.append(OCRExtractionResult(
            position=pos, test_name=item["test_name"][:150], value=str(item["value"])[:50],
            unit=(item.get("unit") or None) and item["unit"][:40], reference_range=(item.get("reference_range") or None) and item["reference_range"][:80],
            flag=item.get("flag"), confidence=item.get("confidence"), low_confidence=bool(item.get("low_confidence")),
            review_reason=item.get("review_reason"), section=item.get("section"), source=item.get("source", "ocr")))


def reparse_from_text(report, source="user"):
    """Rebuild the values / structured details from the report text.

    source="user": the user's corrected text is their own reading, so no OCR confidence applies.
    source="ocr":  re-reading the scanned text (e.g. after a category change); when the scan was
                   read with low confidence every row stays flagged for verification.
    """
    text = report.corrected_text or report.extracted_text or ""
    threshold = current_app.config["OCR_LOW_CONFIDENCE"]
    scan_conf = None
    if source == "ocr" and report.corrected_text is None and report.mean_confidence is not None:
        scan_conf = report.mean_confidence
    lines = [(line.strip(), scan_conf) for line in text.split("\n") if line.strip()]
    results, structured = parse_for_category(report.category, text, lines, threshold)
    for r in results:
        r["source"] = source
    report.patient_name, report.name_needs_review = extract_patient_name(text)
    prefer = r"(?:dod|date\s*of\s*discharge|discharge\s*date)" if report.category == "Discharge Summary" else None
    report.report_date, report.report_date_text = extract_report_date(text, prefer=prefer)
    report.structured_data = structured
    _store_results(report, results)
    a = {"category": report.category, "patient_name": report.patient_name, "report_date": report.report_date,
         "report_date_text": report.report_date_text, "results": results, "structured": structured}
    report.review_notes = _review_notes(a)


def recompute_review_notes(report):
    a = {"category": report.category, "patient_name": report.patient_name, "report_date": report.report_date,
         "report_date_text": report.report_date_text,
         "results": [{"flag": r.flag} for r in report.results], "structured": report.structured_data or {}}
    report.review_notes = _review_notes(a)
