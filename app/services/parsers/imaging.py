"""Imaging (USG / CT / MRI / Doppler / Echo / mammography) and Radiology (X-ray)
report parsing. Text reports only: OCR reads the radiologist's written report;
it does not and cannot interpret an image itself.
"""
import re

from .common import clean, extract_report_date, extract_sections, labelled

MODALITIES = [
    ("X-ray", r"\bx[\s-]?ray\b|\bxray\b|\bradiograph\b|\bcxr\b|\bskiagram\b|\b(?:pa|ap|lateral)\s+view\b"),
    ("CT scan", r"\bct\b|\bcect\b|\bncct\b|\bhrct\b|computed\s+tomography|\bct\s+scan\b"),
    ("MRI", r"\bmri\b|\bmr\s+(?:angio|imaging)\b|magnetic\s+resonance"),
    ("Ultrasound", r"\bultrasound\b|\busg\b|\bsonograph|\bultrasonograph"),
    ("Doppler", r"\bdoppler\b"),
    ("Echocardiogram", r"\b2d\s*echo\b|\bechocardiogra"),
    ("Mammogram", r"\bmammogra"),
    ("PET scan", r"\bpet[\s-]?ct\b|\bpet\s+scan\b"),
]
# imaging modalities -> category "Imaging"; plain radiographs -> "Radiology"
RADIOLOGY_MODALITIES = {"X-ray"}

BODY_PARTS = [
    "chest", "lungs?", "abdomen", "pelvis", "kub", "whole abdomen", "brain", "head", "skull", "neck", "thyroid",
    "cervical spine", "thoracic spine", "lumbar spine", "lumbosacral spine", "spine", "knee", "shoulder", "elbow",
    "wrist", "hand", "hip", "ankle", "foot", "heel", "leg", "femur", "tibia", "forearm", "humerus", "pns", "sinuses?",
    "breast", "liver", "gall ?bladder", "kidneys?", "uterus", "ovar(?:y|ies)", "prostate", "scrotum", "heart",
    "carotid", "orbit", "face", "jaw", "teeth|dental", "obstetric|pregnancy|fetus|foetus",
]
BODY_RE = re.compile(r"\b(" + "|".join(BODY_PARTS) + r")\b", re.I)

HEADINGS = {
    "clinical_history": [r"clinical\s+(?:history|details|indication|information)", r"indication", r"history"],
    "technique": [r"technique", r"protocol"],
    "findings": [r"findings?", r"observations?", r"report", r"description"],
    "impression": [r"impression", r"conclusion", r"opinion", r"diagnosis", r"summary"],
    "recommendation": [r"recommendations?", r"suggest(?:ion|ed)", r"advice", r"advised"],
}
SIGNATURE_RE = re.compile(r"^\s*(?:dr\.?\s|consultant|radiologist|sonologist|reported\s+by|signature|"
                          r"electronically\s+signed|end\s+of\s+report|\*+\s*end)", re.I)


def detect_modality(text):
    found = []
    for name, rx in MODALITIES:
        if re.search(rx, text or "", re.I):
            found.append(name)
    return found


def category_for_modalities(found):
    """Imaging or Radiology, or None when no modality is stated."""
    if not found:
        return None
    imaging = [m for m in found if m not in RADIOLOGY_MODALITIES]
    return "Imaging" if imaging else "Radiology"


def parse_imaging(text, category):
    text = text or ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sections = extract_sections(lines, HEADINGS, stop_re=SIGNATURE_RE)
    examination = labelled(text, r"examination|exam|study|procedure|investigation|scan|test|modality")
    if not examination:  # a title line such as "X-Ray Chest PA View" or "USG Abdomen"
        for line in lines[:12]:
            if detect_modality(line) and len(line) <= 80 and not re.search(r"[:]\s*\S", line):
                examination = clean(line)
                break
    modalities = detect_modality(examination or "") or detect_modality(text)
    body_source = " ".join(filter(None, [labelled(text, r"body\s*part|region|part\s*examined"), examination]))
    body = BODY_RE.findall(body_source) or BODY_RE.findall(sections.get("findings", "")[:200])
    fields = {
        "examination": examination,
        "imaging_type": ", ".join(modalities) or None,
        "body_part": ", ".join(dict.fromkeys(b.lower() for b in body)) or None,
        "findings": sections.get("findings"),
        "impression": sections.get("impression"),
        "observations": sections.get("recommendation"),
        "clinical_history": sections.get("clinical_history"),
        "technique": sections.get("technique"),
        "referring_doctor": labelled(text, r"ref(?:erred)?\s*(?:by|doctor|dr\.?)|referring\s+(?:doctor|physician)"),
    }
    date_value, date_text = extract_report_date(text)
    return {"category": category, "fields": {k: v for k, v in fields.items() if v}, "date_text": date_text}
