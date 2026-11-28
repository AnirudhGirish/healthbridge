"""Prescription parsing.

Each medicine line is split into form, name, strength, dosage, frequency,
duration, route and instructions - but ONLY the parts that are written on the
line. The medicine name is preserved exactly as printed/written. Missing parts
stay empty and are listed in `missing`; lines read with low OCR confidence
(e.g. handwriting) are marked `needs_verification`.
"""
import re

from .common import clean, extract_report_date, labelled

FORM = (r"tab(?:let)?s?|cap(?:sule)?s?|syp|syr(?:up)?|inj(?:ection)?|oint(?:ment)?|drops?|gel|cream|"
        r"susp(?:ension)?|sachet|inhaler|spray|lotion|powder|granules|soln|solution|patch|neb(?:ulisation)?")
FORM_RE = re.compile(rf"^\s*(?:\d{{1,2}}\s*[.)\-]\s*)?(?P<form>{FORM})\b\.?\s+(?P<rest>.+)$", re.I)
NUMBERED_RE = re.compile(r"^\s*(?:\d{1,2}\s*[.)]|rx|℞)\s*(?P<rest>.+)$", re.I)
STRENGTH_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|µg|g|gm|ml|iu|units?|%)(?:\s*/\s*\d*\s*(?:ml|g|tab))?(?![a-z])", re.I)
FREQ_RE = re.compile(
    r"\b(?:[0-2½]\s*-\s*[0-2½]\s*-\s*[0-2½](?:\s*-\s*[0-2½])?|o\.?d\.?|b\.?d\.?|b\.?i\.?d\.?|t\.?d\.?s\.?|t\.?i\.?d\.?|"
    r"q\.?i\.?d\.?|h\.?s\.?|s\.?o\.?s\.?|p\.?r\.?n\.?|stat|q\d{1,2}h|once\s+(?:a\s+)?(?:daily|day|weekly|week)|"
    r"twice\s+(?:a\s+)?(?:daily|day)|thrice\s+(?:a\s+)?(?:daily|day)|(?:one|two|three|four)\s+times\s+(?:a\s+|per\s+)?day|"
    r"every\s+\d{1,2}\s*(?:hours?|hrs?)|at\s+night|at\s+bedtime|daily|weekly|alternate\s+days?)(?![a-z])", re.I)
DURATION_RE = re.compile(r"(?:\bx\s*|×\s*|\bfor\s+)?\b(\d{1,3}\s*(?:days?|d|weeks?|wks?|months?|mo))\b", re.I)
DOSAGE_RE = re.compile(r"\b(?:\d+(?:\.\d+)?|half|½|one|two|three)\s*(?:tablets?|tabs?|caps?|capsules?|ml|tsp|teaspoons?|"
                       r"tbsp|puffs?|drops?|units?|sachets?)\b", re.I)
ROUTE_RE = re.compile(r"\b(oral(?:ly)?|by\s+mouth|p\.o\.|topical(?:ly)?|i\.?v\.?|i\.?m\.?|s\.?c\.?|subcutaneous(?:ly)?|"
                      r"sublingual(?:ly)?|inhal(?:ed|ation)|intranasal|nasal|eye|ear|rectal(?:ly)?|vaginal(?:ly)?|"
                      r"local\s+application)\b", re.I)
INSTR_RE = re.compile(r"\b(after\s+(?:food|meals?|breakfast|lunch|dinner)|before\s+(?:food|meals?|breakfast|lunch|dinner|sleep)|"
                      r"with\s+(?:food|meals?|milk|water)|on\s+(?:an\s+)?empty\s+stomach|empty\s+stomach|at\s+bedtime|"
                      r"if\s+(?:needed|required)|when\s+required|apply\s+[a-z ]+|do\s+not\s+[a-z ]+|avoid\s+[a-z ]+)\b", re.I)
NOT_A_MEDICINE = re.compile(r"\b(patient|name|age|date|diagnosis|doctor|dr\.|consultant|hospital|clinic|address|"
                            r"instructions?|advice|follow|review|signature|reg\.?\s*no)\b", re.I)


def parse_medicine_line(line, confidence=None, threshold=60):
    """Return a medicine dict or None when the line is not a medicine entry."""
    raw = clean(line)
    if not raw or len(raw) < 4:
        return None
    m = FORM_RE.match(raw)
    form, rest = (m.group("form"), m.group("rest")) if m else (None, None)
    if not m:
        n = NUMBERED_RE.match(raw)
        candidate = n.group("rest") if n else raw
        # a line without a dosage form must at least carry a strength and a frequency/duration
        if not (STRENGTH_RE.search(candidate) and (FREQ_RE.search(candidate) or DURATION_RE.search(candidate))):
            return None
        rest = candidate
    if NOT_A_MEDICINE.search(rest.split()[0] if rest.split() else ""):
        return None

    strength = STRENGTH_RE.search(rest)
    freq = FREQ_RE.search(rest)
    cut = min([x.start() for x in (strength, freq, DOSAGE_RE.search(rest), DURATION_RE.search(rest)) if x] or [len(rest)])
    name = clean(rest[:cut])
    if strength and strength.start() == cut:   # keep "Azithromycin 500 mg" together as written
        name = clean(rest[:strength.end()]) if not name else name
    unread = None
    digit_tok = re.search(r"\s\d", name)
    if digit_tok:  # e.g. "Azithromycin 500 wg OP": a misread strength must not become part of the name
        unread = clean(name[digit_tok.start():])        # ("Vitamin D3" keeps its name: D3 starts with a letter)
        name = clean(name[:digit_tok.start()])
    if len(re.findall(r"[A-Za-z]", name)) < 3:
        return None

    duration = DURATION_RE.search(rest[cut:]) if cut < len(rest) else None
    dosage = DOSAGE_RE.search(rest)
    route = ROUTE_RE.search(rest)
    instr = INSTR_RE.findall(rest)
    med = {
        "form": form.title() if form else None,
        "name": name,
        "strength": clean(strength.group(0)) if strength else None,
        "dosage": clean(dosage.group(0)) if dosage else None,
        "frequency": clean(freq.group(0)) if freq else None,
        "duration": clean(duration.group(1)) if duration else None,
        "route": clean(route.group(0)) if route else None,
        "instructions": "; ".join(dict.fromkeys(clean(i) for i in instr)) or None,
        "line": raw,
        "confidence": confidence,
        "source": "ocr",
    }
    med["missing"] = [k for k in ("strength", "dosage", "frequency", "duration") if not med[k]]
    med["unread"] = unread
    # Medicines are high-stakes: a stricter confidence bar than lab values, and anything that
    # could not be parsed (a misread strength or frequency) always needs a human check.
    med["needs_verification"] = bool((confidence is not None and confidence < threshold + 20) or unread)
    return med


def parse_medicines(lines, threshold=60):
    meds, seen = [], set()
    for text, conf in lines:
        if text is None:
            continue
        med = parse_medicine_line(text, conf, threshold)
        if med and med["line"].lower() not in seen:
            seen.add(med["line"].lower())
            meds.append(med)
    return meds


def parse_prescription(text, lines, threshold=60):
    labels = {
        "patient_name": r"patient(?:'s)?\s*name|name",
        "doctor": r"doctor|prescribed\s*by|consultant|physician|dr\.?\s*name",
        "date": r"date|prescription\s*date|visit\s*date",
        "diagnosis": r"diagnosis|provisional\s*diagnosis|impression|c/o|complaints?",
        "instructions": r"instructions?|advice|remarks|note",
        "follow_up": r"follow[\s-]*up|review(?:\s*after|\s*on)?|next\s*visit",
    }
    fields = {k: v for k, v in ((k, labelled(text, rx)) for k, rx in labels.items()) if v}
    if "doctor" not in fields:  # a "Dr. Name" line in the header is also read from the document
        m = re.search(r"^\s*(Dr\.?\s+[A-Z][A-Za-z.\s]{2,60}?)\s*(?:,|\(|$|MBBS|MD|MS)", "\n".join(text.split("\n")[:12]), re.M)
        if m:
            fields["doctor"] = clean(m.group(1))
    medicines = parse_medicines(lines, threshold)
    date_value, date_text = extract_report_date(text, prefer=r"prescription\s*date|date")
    return {
        "category": "Prescription",
        "fields": fields,
        "medicines": medicines,
        # kept for backward compatibility with stored reports and exports
        "medication_lines": [m["line"] for m in medicines],
        "date_text": date_text,
    }
