"""Discharge summary parsing: labelled header fields, clinical sections and the
discharge medication list. Only text present in the document is returned."""
import re

from .common import clean, extract_sections, labelled
from .prescription import parse_medicines

INLINE = {
    "patient_name": r"Patient\s*Name\s*[:\-]\s*(.*?)(?=\s+(?:Department|Age\s*/\s*(?:Gender|Sex)|Age|UHID|IP\s*No)\s*[:\-]|$)",
    "department": r"Department\s*[:\-]\s*(.*?)(?=\s+(?:Consultant|Ward\s*/\s*Bed|Unit)\s*[:\-]|$)",
    "age_gender": r"Age\s*/\s*(?:Gender|Sex)\s*[:\-]\s*(.*?)(?=\s+(?:Consultant|UHID)\s*[:\-]|$)",
    "consultant": r"(?:Consultant|Treating\s+(?:Doctor|Physician)|Attending\s+(?:Doctor|Physician))\s*[:\-]\s*(.*?)(?=\s+Ward\s*/\s*Bed\s*[:\-]|$)",
    "ward_bed": r"Ward\s*/\s*Bed\s*[:\-]\s*(.*)$",
    "uhid": r"UHID\s*(?:No\.?)?\s*[:\-]\s*([A-Za-z0-9\-/]+)",
    "ip_number": r"IP\s*No\.?\s*[:\-]\s*([A-Za-z0-9\-/]+)",
    "admission_date": r"(?:DOA|Date\s*of\s*Admission|Admission\s*Date|Admitted\s*on)\s*[:\-]\s*(.*?)(?=\s+(?:DOD|Date\s*of\s*Discharge|Discharge\s*Date)\s*[:\-]|$)",
    "discharge_date": r"(?:DOD|Date\s*of\s*Discharge|Discharge\s*Date|Discharged\s*on)\s*[:\-]\s*(.*)$",
    "diagnosis": r"(?:(?:Final|Provisional|Primary|Discharge)\s*Diagnosis|Diagnosis)\s*[:\-]\s*(.*?)(?=\s+(?:Condition|Advice|Treatment|Discharge)\b|$)",
    "hospital_name": r"Hospital\s*(?:Name)?\s*[:\-]\s*(.*)$",
}
SECTIONS = {
    "final_diagnosis": [r"final\s+diagnosis"],
    "history_reason": [r"history\s*(?:&|and)\s*reason\s+for\s+admission", r"reason\s+for\s+admission",
                       r"(?:chief|presenting)\s+complaints?", r"clinical\s+(?:history|summary)", r"history\s+of\s+present\s+illness"],
    "examination_findings": [r"(?:general\s+|clinical\s+)?examination(?:\s+findings)?\s*(?:on\s+admission)?", r"on\s+examination"],
    "investigations": [r"investigations?", r"lab(?:oratory)?\s+results"],
    "procedures": [r"procedures?\s*(?:performed|done)?", r"operative\s+procedure", r"surgery\s*(?:performed|done)?", r"operation\s+(?:performed|done)"],
    "treatment_given": [r"treatment\s+(?:given|during\s+(?:hospital\s+)?stay)", r"course\s+in\s+(?:the\s+)?hospital", r"hospital\s+course"],
    "condition_at_discharge": [r"condition\s+(?:at|on)\s+discharge"],
    "discharge_medications": [r"discharge\s+medications?", r"medications?\s+(?:at|on)\s+discharge", r"medicines?\s+advised", r"treatment\s+advised"],
    "discharge_advice": [r"advice\s+on\s+discharge", r"discharge\s+advice", r"advice", r"recommendations?", r"instructions?"],
    "follow_up": [r"follow[\s-]*up(?:\s+instructions)?", r"review\s+(?:after|on)", r"next\s+visit"],
}
SIGNATURE_RE = re.compile(r"^\s*(?:signature|signed|authori[sz]ed\s+signatory|dr\.?\s+[a-z]+\s*$)", re.I)


def parse_discharge(text, lines_with_conf, threshold=60):
    text = text or ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    fields = {}
    for key, pattern in INLINE.items():
        m = re.search(pattern, text, re.I | re.M)
        if m and clean(m.group(1)):
            fields[key] = clean(m.group(1))
    if "hospital_name" not in fields:  # first header line naming a hospital, as printed
        for line in lines[:5]:
            if re.search(r"\b(hospital|medical\s+cent(?:re|er)|nursing\s+home|institute|clinic)\b", line, re.I) and len(line) <= 80:
                fields["hospital_name"] = clean(line)
                break
    sections = extract_sections(lines, SECTIONS, stop_re=SIGNATURE_RE)
    med_section = sections.pop("discharge_medications", "")
    for key, value in sections.items():
        if key == "final_diagnosis" and fields.get("diagnosis") and value.lower() in fields["diagnosis"].lower():
            continue
        fields.setdefault(key, value)
    for key, value in list(fields.items()):
        if key in ("discharge_advice", "follow_up") and len(value) < 2:
            fields.pop(key)
    if "follow_up" not in fields:
        follow = labelled(text, r"follow[\s-]*up|review")
        if follow:
            fields["follow_up"] = follow

    # medicines: parse the discharge-medication block line by line (keeps OCR confidence)
    in_block, block = False, []
    start = re.compile(r"discharge\s+medications?|medications?\s+(?:at|on)\s+discharge|medicines?\s+advised|treatment\s+advised", re.I)
    stop = re.compile(r"advice|follow[\s-]*up|condition\s+(?:at|on)\s+discharge|signature|date\s*[:\-]", re.I)
    for t, conf in lines_with_conf:
        if t is None:
            in_block = False
            continue
        if start.search(t):
            in_block = True
            continue
        if in_block and stop.search(t):
            in_block = False
        if in_block:
            block.append((t, conf))
    medicines = parse_medicines(block, threshold)
    if not medicines and med_section:
        medicines = parse_medicines([(med_section, None)], threshold)
    return {
        "category": "Discharge Summary",
        "fields": fields,
        "medicines": medicines,
        "medication_lines": [m["line"] for m in medicines],
    }
