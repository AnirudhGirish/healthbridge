"""Optional AI reading of a medical document (Gemini vision). OPT-IN per upload.

Only runs when the patient ticks "Use AI to read this document" AND
GEMINI_API_KEY is configured. The document is then sent to Google Gemini, which
is disclosed next to the checkbox. Rules applied to the AI's answer:

* It never overrides anything local OCR read - it only fills gaps.
* Every AI-read item is marked source="ai" and "verify against the original".
* LOW / IN RANGE / HIGH is always recomputed locally from the value and the
  printed reference range; the AI's own interpretation is not used.
* Strings are length-capped and type-checked; unexpected shapes are dropped.
"""
import json
import logging

from . import gemini_config

logger = logging.getLogger(__name__)

CATEGORIES = ("Blood Test", "Urine Test", "Imaging", "Radiology", "Prescription", "Discharge Summary")

PROMPT = """You are reading ONE uploaded document for a patient-records app. Transcribe, do not interpret.

Return ONLY a JSON object with these keys:
- transcript: the full text of the document, line by line exactly as written (keep table rows on one line:
  "Hemoglobin 11.2 g/dL 13.0 - 17.0"). Write [unclear] for words you cannot read.
- is_medical_document: true only for a lab report, prescription, imaging/radiology report or discharge summary.
- document_type: one of "Blood Test", "Urine Test", "Imaging" (ultrasound/CT/MRI/Doppler/echo), "Radiology" (X-ray),
  "Prescription", "Discharge Summary", "Other medical", "Not medical".
- patient_name, report_date, doctor_name, hospital_name: exactly as written, or "".
- tests: [{"name","value","unit","reference_range"}] for every lab parameter, exactly as printed.
- medicines: [{"name","strength","dosage","frequency","duration","route","instructions","legible"}]; legible=false
  when you are not sure you read the handwriting correctly.
- fields: object of strings for anything else that is labelled in the document (e.g. examination, body_part, findings,
  impression, diagnosis, admission_date, discharge_date, procedures, treatment_given, follow_up, advice).

STRICT RULES: copy text exactly as written; use "" for anything absent or unreadable; never guess a medicine,
dose, value or name; never add interpretation, diagnosis or status that is not written on the document."""

MAX_STR = 300


def available():
    return gemini_config.is_configured()


def _s(v, limit=MAX_STR):
    return str(v).strip()[:limit] if isinstance(v, (str, int, float)) and str(v).strip() else None


def _clean_result(data):
    if not isinstance(data, dict):
        raise ValueError("AI reply is not an object")
    doc_type = data.get("document_type") if data.get("document_type") in CATEGORIES else None
    out = {
        "is_medical": data.get("is_medical_document") is True,
        "document_type": doc_type,
        "patient_name": _s(data.get("patient_name"), 100),
        "report_date": _s(data.get("report_date"), 40),
        "doctor_name": _s(data.get("doctor_name"), 120),
        "hospital_name": _s(data.get("hospital_name"), 160),
        "tests": [], "medicines": [], "fields": {},
        "transcript": (data.get("transcript") or "")[:30000] if isinstance(data.get("transcript"), str) else "",
    }
    for t in data.get("tests") or []:
        if isinstance(t, dict) and _s(t.get("name"), 150) and _s(t.get("value"), 50):
            out["tests"].append({"test_name": _s(t["name"], 150), "value": _s(t["value"], 50),
                                 "unit": _s(t.get("unit"), 40), "reference_range": _s(t.get("reference_range"), 80)})
    for m in data.get("medicines") or []:
        if isinstance(m, dict) and _s(m.get("name"), 150):
            med = {k: _s(m.get(k), 120) for k in ("strength", "dosage", "frequency", "duration", "route", "instructions")}
            med.update(name=_s(m["name"], 150), form=None, line=None, confidence=None, source="ai",
                       needs_verification=True)
            med["missing"] = [k for k in ("strength", "dosage", "frequency", "duration") if not med[k]]
            med["legible"] = m.get("legible") is not False
            out["medicines"].append(med)
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    for k, v in list(fields.items())[:30]:
        key = "".join(c if c.isalnum() else "_" for c in str(k).lower())[:40].strip("_")
        if key and _s(v, 2000):
            out["fields"][key] = _s(v, 2000)
    return out


def read_document(data, mime_type):
    """Return the cleaned AI reading. Raises on any failure (callers fall back to OCR only)."""
    if not available():
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    from google.genai import types

    client = gemini_config.get_client()
    response = client.models.generate_content(
        model=gemini_config.gemini_model_name(),
        contents=[types.Part.from_bytes(data=data, mime_type=mime_type), PROMPT],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0,
            http_options=types.HttpOptions(timeout=gemini_config.REQUEST_TIMEOUT_MS),
        ),
    )
    text = (getattr(response, "text", None) or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return _clean_result(json.loads(text))
