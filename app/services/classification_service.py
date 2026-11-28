"""Automatic medical-document classification and validation.

Works on the OCR-extracted text (never on the image itself) using weighted,
auditable keyword and structure signals. Every decision returns the evidence
that produced it so the UI and the audit log can show WHY a document was
classified or rejected.

Design rules:
- A document is only "medical" with multiple independent signals (parameters,
  reference ranges, patient/doctor blocks, report headers). A resume that
  mentions "cardiology" or "hospital" must NOT pass.
- Ambiguity is honest: low-confidence classifications land in "Other" with the
  evidence stored, instead of a confident wrong guess.
- Never invents a category for a document that is not medical.
"""
import re

# --- signals -----------------------------------------------------------------

# Non-medical documents that must be rejected outright, even if they mention
# medical words (a doctor's resume, a hospital visiting card, ...).
NON_MEDICAL_BLOCKERS = re.compile(
    r"\b(curriculum\s*vitae|\bcv\b|resume|work\s*experience|employment|qualification[s]?\s*:?|"
    r"references\s+available|objective:|skills:|hobbies|marital\s+status|"
    r"aadhaar|aadhar|pan\s*card|driving\s+licen[cs]e|passport\s*(no|number)|voter\s*id|"
    r"identity\s*card|visiting\s*card|business\s*card|nationality|religion)\b",
    re.I,
)

CATEGORY_KEYWORDS = {
    "Blood Test": [
        "complete blood count", "blood count", "cbc", "hemoglobin", "haemoglobin", "platelet",
        "wbc", "rbc", "esr", "blood sugar", "fasting blood", "hba1c", "glycated",
        "cholesterol", "triglyceride", "hdl", "ldl", "urea", "creatinine", "bilirubin",
        "sgpt", "sgot", "alt", "ast", "thyroid", "tsh", "t3", "t4", "vitamin d", "vitamin b12",
        "biochemistry", "liver function", "kidney function", "lipid profile", "thyroid profile",
        "blood investigation", "pathology", "serum",
    ],
    "Urine Test": [
        "urine", "urinalysis", "urine routine", "urine examination", "urine microscopy",
        "pus cells", "epithelial cells", "casts", "crystals", "albumin", "ketone bodies",
        "bile salt", "bile pigment", "specific gravity", "urine sugar", "c/s",
        "routine examination",
    ],
    "Radiology": [
        "x-ray", "x ray", "xray", "radiograph", "radiology", "radiologist",
        "chest x-ray", "cxr", "pa view", "ap view", "radiological",
    ],
    "Imaging": [
        "ultrasound", "usg", "sonography", "ct scan", "ct abdomen", "ct chest", "ct head",
        "mri", "mri scan", "doppler", "echocardiogram", "2d echo", "mammogram",
        "scan of", "contrast study", "hsg", "imaging",
    ],
    "Prescription": [
        "prescription", "rx", "tablet", "tab.", "capsule", "cap.", "syrup", "injection",
        "ointment", "drops", "sachet", "suspension", "chewable", "mg)", "ml)",
        "od", "bd", "tds", "qid", "sos", "1-0-1", "0-0-1", "1-1-1", "twice a day",
        "once a day", "after food", "before food", "prescribed by", "prescriber",
    ],
    "Discharge Summary": [
        "discharge summary", "discharge", "discharged", "date of admission", "admission date",
        "dod", "date of discharge", "course in hospital", "hospitalisation", "hospitalization",
        "provisional diagnosis", "final diagnosis", "treatment given", "treatment during",
        "advice on discharge", "discharge advice", "condition at discharge", "follow up",
    ],
}

# General medical-document structure signals (independent of any category).
STRUCTURE_SIGNALS = {
    "patient_block": re.compile(r"\bpatient\s*(name|id|details)?\s*[:\-]", re.I),
    "name_label": re.compile(r"^\s*name\s*[:\-]", re.I | re.M),
    "age_sex": re.compile(r"\bage\s*[/ )]*(years)?\s*[:\-]?\s*\d+", re.I),
    "doctor_block": re.compile(r"\b(dr\.?|doctor|consultant|physician|surgeon)\b", re.I),
    "hospital_block": re.compile(r"\b(hospital|clinic|laboratory|lab(oratory)?|diagnostic|medical centre|nursing home)\b", re.I),
    "reference_range": re.compile(r"\d+(\.\d+)?\s*[-–to]+\s*\d+(\.\d+)?"),
    "medical_unit": re.compile(r"\b(mg/dl|g/dl|mmol/l|meq/l|g%|gm%|mmhg|iu/l|u/l|ng/ml|µg/dl|mcg/dl)\b", re.I),
    "report_date": re.compile(r"\b(date|dated|reported|collected)\s*[:\-]?\s*\d", re.I),
    "impression_finding": re.compile(r"\b(impression|findings|provisional diagnosis|diagnosis)\s*[:\-]", re.I),
}

MEDICAL_TERM_HINT = re.compile(
    r"\b(ha?emoglobin|patient|dose|diagnosis|symptom|treatment|tab(?:let)?|laboratory|"
    r"examination|investigation|reference\s+range|blood|urine|x-?ray|ultrasound|prescribed)\b",
    re.I,
)

MIN_TEXT_LENGTH = 30        # below this there is not enough content to judge
MIN_MEDICAL_SCORE = 2.0     # independent structural signals required
CATEGORY_MARGIN = 1.25      # winner must beat runner-up by this factor


def _hits(text, terms):
    """Count keyword hits with word boundaries so short tokens like 'od' or
    'tsh' never match inside unrelated words ('method', 'woman')."""
    found = []
    lowered = text.lower()
    for term in terms:
        if re.search(r"(?<![\w])" + re.escape(term) + r"(?![\w])", lowered):
            found.append(term)
    return found


def _unique_term_count(found):
    return len(set(found))


def analyze_document(text):
    """Return the full analysis used by both validation and classification."""
    text = text or ""
    analysis = {
        "text_length": len(text.strip()),
        "blocker": None,
        "signals": {},
        "medical_score": 0.0,
        "category_scores": {},
        "evidence": {},
    }

    match = NON_MEDICAL_BLOCKERS.search(text)
    if match:
        analysis["blocker"] = match.group(0).strip().lower()

    for name, pattern in STRUCTURE_SIGNALS.items():
        if pattern.search(text):
            analysis["signals"][name] = True
            analysis["medical_score"] += 1.0

    # A generic medical term alone proves little; it adds half a signal.
    term_hits = _unique_term_count(MEDICAL_TERM_HINT.findall(text))
    if term_hits:
        analysis["signals"]["medical_terms"] = term_hits
        analysis["medical_score"] += min(term_hits, 3) * 0.5

    for category, terms in CATEGORY_KEYWORDS.items():
        found = _hits(text, terms)
        score = float(_unique_term_count(found))
        analysis["category_scores"][category] = score
        if found:
            analysis["evidence"][category] = sorted(set(found))[:6]

    return analysis


def is_medical_document(text):
    """(is_medical, reason). Conservative: resumes, ID cards, visiting cards,
    screenshots and photos of people are rejected."""
    analysis = analyze_document(text)

    if analysis["text_length"] < MIN_TEXT_LENGTH:
        return False, "Too little readable text for a medical document."

    if analysis["blocker"] and analysis["medical_score"] < MIN_MEDICAL_SCORE + 2:
        # A CV/ID/visiting-card marker plus weak medical signals -> not a report.
        # (A genuine hospital document can mention "passport number" as patient ID,
        #  but then the structural medical signals far exceed the threshold.)
        return False, f"Document looks like a {analysis['blocker']}, not a medical report."

    if analysis["medical_score"] < MIN_MEDICAL_SCORE:
        return False, "No medical report structure was detected (no parameters, patient details, reference ranges or clinical sections)."

    return True, ""


def classify_document(text):
    """Classify extracted report text.

    Returns {"category", "confidence" (0-1), "evidence", "reason"}.
    Falls back to "Other" (with confidence 0) when the winner is not clearly
    ahead, when nothing scored, or when the text is not medical at all.
    """
    analysis = analyze_document(text)

    # Imaging vs Radiology share the same sections (findings/impression);
    # a document that shows BOTH scan (CT/USG/MRI) and X-ray evidence is
    # categorised by the stronger signal.
    ranked = sorted(analysis["category_scores"].items(), key=lambda kv: kv[1], reverse=True)

    # A report that states its scan modality (X-ray, CT/HRCT, MRI, USG, Doppler, echo …) and has report
    # sections (findings / impression) is an imaging or radiology report even when its wording matches
    # few keywords ("HRCT Chest" does not contain the keyword "ct chest") - unless another category is
    # clearly stronger, e.g. a discharge summary that mentions "CT scan done".
    from .parsers.imaging import category_for_modalities, detect_modality
    stated = category_for_modalities(detect_modality(text))
    if stated and analysis["signals"].get("impression_finding"):
        other = max((score for cat, score in ranked if cat not in ("Imaging", "Radiology")), default=0)
        scan = analysis["category_scores"]["Imaging"] + analysis["category_scores"]["Radiology"]
        if other < 3 or scan >= other:
            return {"category": stated, "confidence": min(0.99, (scan + 2) / (scan + 6)),
                    "evidence": analysis["evidence"].get(stated, []) or detect_modality(text),
                    "reason": "", "also_contains": []}

    if not ranked or ranked[0][1] <= 0:
        return {"category": "Other", "confidence": 0.0, "evidence": [], "reason": "no category signals", "also_contains": []}

    winner, winner_score = ranked[0]
    runner_up, runner_score = ranked[1] if len(ranked) > 1 else (None, 0.0)

    confidence = min(0.99, winner_score / (winner_score + 4.0))
    also = []

    # Imaging vs Radiology: the stated modality decides (X-ray -> Radiology; USG/CT/MRI -> Imaging),
    # because both share the same vocabulary (findings, impression, radiologist ...).
    scan_scores = analysis["category_scores"]["Imaging"] + analysis["category_scores"]["Radiology"]
    if winner in ("Imaging", "Radiology") or {winner, runner_up} == {"Imaging", "Radiology"}:
        from .parsers.imaging import category_for_modalities, detect_modality
        by_modality = category_for_modalities(detect_modality(text))
        # a stated modality plus report sections (findings/impression) is enough on its own
        if by_modality and (scan_scores >= 2 or analysis["signals"].get("impression_finding")):
            return {"category": by_modality, "confidence": min(0.99, scan_scores / (scan_scores + 4.0)),
                    "evidence": analysis["evidence"].get(by_modality, []) or detect_modality(text),
                    "reason": "", "also_contains": []}

    # A combined lab report (blood + urine sections) is filed under the stronger section;
    # the parser keeps each section's parameters separately, so nothing is duplicated.
    if {winner, runner_up} == {"Blood Test", "Urine Test"} and winner_score >= 2 and runner_score >= 2:
        also = [runner_up]
        return {"category": winner, "confidence": confidence, "evidence": analysis["evidence"].get(winner, []),
                "reason": "", "also_contains": also}

    if winner_score < 2:
        return {"category": "Other", "confidence": confidence, "evidence": analysis["evidence"].get(winner, []),
                "reason": "weak category signals", "also_contains": []}

    if runner_score and winner_score < runner_score * CATEGORY_MARGIN:
        return {"category": "Other", "confidence": confidence, "evidence": analysis["evidence"].get(winner, []),
                "reason": "ambiguous between " + winner + " and " + str(runner_up), "also_contains": []}

    return {
        "category": winner,
        "confidence": confidence,
        "evidence": analysis["evidence"].get(winner, []),
        "reason": "",
        "also_contains": also,
    }
