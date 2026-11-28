"""Helpers shared by every report parser.

Rule for everything in this package: a value is only returned when it was read
from the document itself. Nothing is guessed, defaulted or "completed".
"""
import re
from datetime import date, datetime, timedelta

# ----------------------------------------------------------------- patient name
PATIENT_NAME_RE = re.compile(
    r"^\s*(?:patient(?:'s)?(?:\s*name)?|name(?:\s*of\s*(?:the\s*)?patient)?|pt\.?\s*name|reg(?:istration)?\s*name)"
    r"\s*[:\-]\s*(?:(?:mr|mrs|ms|miss|master|baby|smt|shri|sri)\.?\s+)?"
    r"([A-Za-z][A-Za-z .'\-]{1,80}?[A-Za-z.'\-])"
    r"(?=\s{2,}|\s+(?:age|sex|gender|uhid|mrn|id|ip|op|dob|ref|date|department|ward)\b|\s*[|,]|\s*$)",
    re.I | re.M,
)
NAME_JUNK_RE = re.compile(r"\b(result|reference|unit|range|investigation|method|specimen)\b", re.I)


def extract_patient_name(text):
    """(name, needs_review). Only labelled lines ("Patient: ...", "Name: ...") in
    the header area (first 25 lines) are trusted. Unreadable -> (None, True)."""
    header = "\n".join((text or "").split("\n")[:25])
    for match in PATIENT_NAME_RE.finditer(header):
        name = re.sub(r"\s{2,}.*$", "", match.group(1)).strip(" .,-'")
        if 2 <= len(name) <= 100 and not NAME_JUNK_RE.search(name) and len(re.findall(r"[A-Za-z]", name)) >= 2:
            return name, False
    return None, True


# ----------------------------------------------------------------- dates
MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
DATE_PATTERN = (r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
                r"\d{1,2}(?:st|nd|rd|th)?[\s\-]+[A-Za-z]{3,9}[\s\-,]+\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
# Ordered by how well the label identifies the report date.
DATE_LABELS = [
    r"report(?:ed|ing)?\s*(?:on|date|dt\.?)?",
    r"date\s*of\s*(?:report|study|exam(?:ination)?|scan|discharge)",
    r"(?:study|exam(?:ination)?|scan|prescription|visit|consultation)\s*date",
    r"(?:dod|discharge\s*date)",
    r"(?:sample\s*)?collect(?:ed|ion)\s*(?:on|date)?|sample\s*date|received\s*(?:on|date)?",
    r"date",
]
DATE_LABEL_RES = [re.compile(r"(?<![A-Za-z])(?:" + lab + r")\s*[:\-]?\s*" + DATE_PATTERN, re.I) for lab in DATE_LABELS]


def parse_date_text(raw):
    """Day-first parsing (Indian reports). Returns a date or None - never a guess."""
    raw = (raw or "").strip().rstrip(".,")
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", raw)
    try:
        if m:
            d, mo, y = (int(g) for g in m.groups())
            y = y + 2000 if y < 100 else y
            return date(y, mo, d)
        m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw)
        if m:
            return date(*(int(g) for g in m.groups()))
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[\s\-]+([A-Za-z]{3,9})[\s\-,]+(\d{2,4})", raw)
        if m and m.group(2)[:3].lower() in MONTHS:
            y = int(m.group(3))
            return date(y + 2000 if y < 100 else y, MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
        m = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", raw)
        if m and m.group(1)[:3].lower() in MONTHS:
            return date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    except ValueError:
        return None
    return None


def plausible(d):
    return d is not None and date(1950, 1, 1) <= d <= date.today() + timedelta(days=1)


def extract_report_date(text, prefer=None):
    """(date|None, text_as_printed|None). `prefer` is an extra label regex tried first."""
    text = text or ""
    regexes = list(DATE_LABEL_RES)
    if prefer:
        regexes.insert(0, re.compile(r"(?<![A-Za-z])(?:" + prefer + r")\s*[:\-]?\s*" + DATE_PATTERN, re.I))
    for rx in regexes:
        for m in rx.finditer(text):
            raw = m.group(1).strip()
            d = parse_date_text(raw)
            if plausible(d):
                return d, raw
            if d is None and raw:
                return None, raw  # printed but not parseable -> keep exactly as printed, flag for review
    return None, None


# ----------------------------------------------------------------- sections
def clean(value):
    return re.sub(r"\s+", " ", value or "").strip(" :-\t|")


def extract_sections(lines, headings, stop_re=None):
    """Collect text under each heading until the next known heading.

    headings: {key: [regex, ...]} matched at the start of a line. Text after the
    heading on the same line ("Impression: normal study") is kept.
    Returns {key: "joined text"} for sections that had content.
    """
    compiled = [(key, re.compile(r"^\s*(?:" + "|".join(pats) + r")\b\s*[:\-.]?\s*(.*)$", re.I))
                for key, pats in headings.items()]
    out, current = {}, None
    for line in lines:
        hit = None
        for key, rx in compiled:
            m = rx.match(line)
            if m:
                hit = (key, m.group(1))
                break
        if hit:
            current = hit[0]
            if hit[1].strip():
                out.setdefault(current, []).append(hit[1].strip())
            continue
        if stop_re and stop_re.search(line):
            current = None
            continue
        if current:
            out.setdefault(current, []).append(line.strip())
    return {k: clean(" ".join(v)) for k, v in out.items() if clean(" ".join(v))}


def labelled(text, label_regex):
    """Value of the first 'Label: value' line, or None."""
    m = re.search(r"^\s*(?:" + label_regex + r")\s*[:\-]\s*(.+?)\s*$", text or "", re.I | re.M)
    return clean(m.group(1)) if m else None


def today_iso():
    return datetime.now().date().isoformat()
