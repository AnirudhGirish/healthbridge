"""Blood and urine laboratory report parsing.

Every parsed row carries either a status computed from the reference range
printed on THAT row (low / normal / high, or abnormal for qualitative urine
findings) or a specific `review_reason` explaining what could not be read.
A status is never invented: no printed range -> no status, and the reason says so.
"""
import re

# ----------------------------------------------------------------- shared regexes
UNIT_RE = re.compile(
    r"^(%|g/?dl|gm/?dl|gms?/?dl|gm%|g%|mg/?dl|mg/l|g/l|mmol/l|"
    r"[µμu]mol/l|meq/l|m?iu/l|u/l|[µμu]iu/ml|miu/ml|"
    r"ng/ml|pg/ml|ng/dl|[µμu]g/dl|[µμu]g/l|pg|fl|"
    r"mm/hr|mm/1st\s?hr|/?cumm|cells/cumm|/cmm|"
    r"cells/[µμu]?l|/[µμu]?l|"
    r"(x\s?)?10\^?[3669]\s?/\s?[µμu]?l|"
    r"thou/[µμu]l|k/[µμu]l|m/[µμu]l|"
    r"mill(ion)?s?/cumm|mill(ion)?/[µμu]?l|"
    r"lakhs?/cumm|lakhs?/[µμu]?l|"
    r"/?mm3|/hpf|/lpf|sec(onds)?|ratio|bpm|mmhg|mm\s?hg|"
    r"iu/ml|u/ml|mg/24\s?h(rs?)?|ml/min(/1\.73\s?m2)?)$",
    re.I,
)
NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
VALUE_RE = re.compile(rf"(?<![\w.,/-])(?P<op>[<>])?\s?(?P<num>{NUM})(?![\w/])(?!\s?[-–:]\s?\d{{1,2}}\s?[-–:])")
RANGE_RE = re.compile(rf"(?P<lo>{NUM})\s*(?:-|–|—|to)\s*(?P<hi>{NUM})")
BOUND_RE = re.compile(rf"(?P<op><=?|>=?|≤|≥|up\s?to|less than|below|more than|above)\s*(?P<n>{NUM})", re.I)
SKIP_NAME = re.compile(
    r"\b(age|date|dob|d\.o\.b|phone|mobile|tel|fax|id|uhid|mrn|no|number|page|time|pin|pincode|flat|"
    r"collected|reported|received|registered|ref|referred|sample|specimen|patient|address|bill|"
    r"invoice|sex|gender|dr|doctor|lab|road|street|floor|years?|yrs?|email|www|test|result|unit|"
    r"range|interval|method|investigation|name)\b",
    re.I,
)

BLOOD_HEADING = re.compile(
    r"\b(complete\s+blood\s+count|c\.?b\.?c\.?|ha?emogram|ha?ematology|lipid\s+profile|liver\s+function|"
    r"kidney\s+function|renal\s+function|thyroid\s+(profile|function)|blood\s+sugar|glucose|biochemistry|"
    r"serum|electrolytes|hba1c|blood\s+investigation)\b", re.I)
URINE_HEADING = re.compile(r"\b(urine|urinalysis|urine\s+(routine|examination|microscopy)|physical\s+examination|"
                           r"chemical\s+examination|microscopic\s+examination)\b", re.I)

QUAL_WORDS = (r"Negative|Positive|Trace|Nil|Absent|Present|Not\s+Seen|Not\s+Detected|Detected|Occasional|Few|"
              r"Moderate|Many|Plenty|Numerous|Slightly\s+Turbid|Turbid|Hazy|Clear|Pale\s+Yellow|Straw|Dark\s+Yellow|"
              r"Yellow|Amber|Red|Brown|Normal|\+{1,4}|[1-4]\+")
QUAL_RE = re.compile(rf"^([A-Za-z][A-Za-z /()\-]+?)\s*[:\-]?\s+({QUAL_WORDS})\b\s*(.*)$", re.I)
QUAL_ONLY_RE = re.compile(rf"\b({QUAL_WORDS})\b", re.I)
URINE_RANGE_VALUE_RE = re.compile(
    r"^([A-Za-z][A-Za-z /()\-]+?)\s*[:\-]?\s+(\d+\s*[-–]\s*\d+)\s*(/\s?hpf|/\s?lpf|cells/hpf)?\s*(.*)$", re.I)

NEGATIVE_REFS = {"negative", "nil", "absent", "not seen", "not detected", "normal"}
POSITIVE_FINDINGS = {"positive", "present", "trace", "detected", "+", "++", "+++", "++++", "1+", "2+", "3+", "4+",
                     "many", "plenty", "numerous", "moderate"}
CLEAR_REFS = {"clear"}
CLOUDY = {"turbid", "slightly turbid", "hazy"}


# genuine analyte names shorter than three letters
SHORT_ANALYTES = {"ph", "hb", "na", "k", "cl", "ca", "t3", "t4", "fe", "mcv", "mch", "rbc", "wbc", "esr", "crp", "tsh"}


def _num(s):
    return float(s.replace(",", ""))


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def parse_range(text):
    """-> (display, low|None, high|None) or None"""
    text = text or ""
    m = RANGE_RE.search(text)
    if m:
        lo, hi = _num(m.group("lo")), _num(m.group("hi"))
        if lo < hi:
            return f"{m.group('lo')} - {m.group('hi')}", lo, hi
    m = BOUND_RE.search(text)
    if m:
        op = m.group("op").lower().replace(" ", "")
        n = _num(m.group("n"))
        if op in ("<", "<=", "≤", "upto", "lessthan", "below"):
            return f"< {m.group('n')}", None, n
        return f"> {m.group('n')}", n, None
    return None


def compute_flag(value, unit, reference_range, trusted=True):
    """low / normal / high from the value and the range printed on the report.

    Returns None when the value is not trusted (low OCR confidence and not
    verified), when no range was read, or when the value is not numeric. The unit
    is NOT required: the range printed on the same row uses the row's unit, and a
    missing unit is reported separately as something to check.
    """
    if not trusted or not reference_range:
        return None
    try:
        v = _num(str(value).strip().lstrip("<>").strip())
    except (ValueError, AttributeError):
        return None
    rng = parse_range(reference_range)
    if not rng:
        return None
    _, lo, hi = rng
    if lo is not None and v < lo:
        return "low"
    if hi is not None and v > hi:
        return "high"
    return "normal"


def review_reason(item, low_confidence):
    """What a person must check for this row (None when nothing is missing)."""
    reasons = []
    if low_confidence:
        reasons.append("value read with low OCR confidence – compare with the original")
    if item.get("flag") is None and not low_confidence:
        if not item.get("reference_range"):
            reasons.append("no reference range printed on this row – status cannot be determined")
        else:
            reasons.append("reference range could not be compared with the value")
    if not item.get("unit") and re.search(r"\d", str(item.get("value", ""))) and item.get("section") != "Urine Test":
        reasons.append("unit not read")
    return "; ".join(reasons)[:200] or None


# ----------------------------------------------------------------- blood / numeric rows
def parse_lab_line(line):
    """Extract a numeric result, unit and reference range from one row (or None)."""
    line = re.sub(r"[|\t]+", " ", line or "").strip()
    line = re.sub(r"\s{2,}", " ", line)
    m = VALUE_RE.search(line)
    if not m:
        return None
    name = line[:m.start()].strip(" :=-–.*")
    short_ok = name.lower() in SHORT_ANALYTES
    if (len(re.findall(r"[A-Za-z]", name)) < 3 and not short_ok) or len(name) > 60 or SKIP_NAME.search(name):
        return None
    value = (m.group("op") or "") + m.group("num")
    rest = line[m.end():].strip()
    unit = None
    tokens = rest.split()
    for width in (2, 1):
        if len(tokens) >= width:
            candidate = "".join(tokens[:width])
            if UNIT_RE.fullmatch(candidate):
                unit = " ".join(tokens[:width])
                rest = " ".join(tokens[width:])
                break
    rng = parse_range(rest)
    if unit is None:
        for token in reversed(rest.split()):
            if UNIT_RE.fullmatch(token):
                unit = token
                break
    return {"test_name": name, "value": value, "unit": unit, "reference_range": rng[0] if rng else None}


# ----------------------------------------------------------------- urine rows
def _qualitative_flag(value, reference):
    actual, expected = _norm(value), _norm(reference)
    if not expected:
        return None
    if actual == expected:
        return "normal"
    if expected in NEGATIVE_REFS and actual in NEGATIVE_REFS:
        return "normal"
    if expected in NEGATIVE_REFS and actual in POSITIVE_FINDINGS:
        return "abnormal"
    if expected in CLEAR_REFS and actual in CLOUDY:
        return "abnormal"
    if expected in ("few", "occasional") and actual in ("many", "plenty", "numerous", "moderate"):
        return "abnormal"
    return None


def parse_urine_line(line):
    """Urine rows: microscopy ranges (Pus cells 2-4 /hpf 0-5), numeric rows
    (Specific gravity 1.020 1.005-1.030) and qualitative rows (Albumin Nil Nil)."""
    line = re.sub(r"[|\t]+", " ", line or "").strip()
    line = re.sub(r"\s{2,}", " ", line)
    if not line:
        return None

    m = URINE_RANGE_VALUE_RE.match(line)
    if m and not SKIP_NAME.search(m.group(1)):
        name, value, unit, rest = m.group(1).strip(), re.sub(r"\s", "", m.group(2)), (m.group(3) or "").replace(" ", ""), m.group(4)
        rng = parse_range(rest)
        item = {"test_name": name, "value": value, "unit": unit or None, "reference_range": rng[0] if rng else None,
                "flag": None}
        if rng:
            v_lo, v_hi = (_num(x) for x in re.split(r"[-–]", value))
            _, lo, hi = rng
            item["flag"] = "high" if hi is not None and v_hi > hi else ("low" if lo is not None and v_lo < lo else "normal")
        return item

    m = QUAL_RE.match(line)
    if m and not SKIP_NAME.search(m.group(1)) and not re.search(r"\d", m.group(1)):
        name, value, rest = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        unit = None
        um = re.match(r"(/\s?hpf|/\s?lpf)\s*(.*)$", rest, re.I)
        if um:
            unit, rest = um.group(1).replace(" ", ""), um.group(2)
        ref = QUAL_ONLY_RE.search(rest)
        reference = ref.group(1) if ref else None
        return {"test_name": name, "value": value, "unit": unit, "reference_range": reference,
                "flag": _qualitative_flag(value, reference)}

    item = parse_lab_line(line)
    if item:
        item["flag"] = None  # computed by the caller with the confidence guard
        return item
    return None


# ----------------------------------------------------------------- whole report
def is_heading(text):
    """A section title such as "ROUTINE URINE EXAMINATION" - not a result row like "Glucose Nil Nil"."""
    if re.search(r"\d", text) or len(text.split()) > 6 or QUAL_RE.match(text):
        return False
    return bool(URINE_HEADING.search(text) or BLOOD_HEADING.search(text))

def parse_lab_report(lines, threshold, primary):
    """Parse every row of a lab report. Rows under a urine heading are parsed as
    urine results and rows under a blood heading as blood results, so a combined
    report keeps each parameter exactly once, in its own section.

    lines: [(text, confidence|None)]; a (None, None) entry marks the start of a
    second pass over the same page (e.g. reconstructed table rows) and resets
    the section to the report's primary category.
    """
    results, seen = [], set()
    section = primary
    for text, conf in lines:
        if text is None:
            section = primary
            continue
        if is_heading(text):
            section = "Urine Test" if URINE_HEADING.search(text) else "Blood Test"
            continue
        item = parse_urine_line(text) if section == "Urine Test" else parse_lab_line(text)
        if not item:
            continue
        key = (item["test_name"].lower(), str(item["value"]).lower())
        if key in seen:
            continue
        seen.add(key)
        low = conf is not None and conf < threshold
        item["section"] = section
        item["confidence"] = conf
        item["low_confidence"] = low
        if low:
            item["flag"] = None
        elif item.get("flag") is None:
            item["flag"] = compute_flag(item["value"], item["unit"], item["reference_range"], trusted=True)
        item["review_reason"] = review_reason(item, low)
        results.append(item)
    return results


def parse_lab_values(lines, threshold):
    """Backwards-compatible: numeric rows only, no sections."""
    out = []
    for item in parse_lab_report(lines, threshold, "Blood Test"):
        out.append(item)
    return out


def summarize(results):
    abnormal = [r for r in results if r.get("flag") in ("low", "high", "abnormal")]
    review = [r for r in results if r.get("flag") is None]
    return {"total": len(results), "abnormal": len(abnormal), "needs_review": len(review)}
