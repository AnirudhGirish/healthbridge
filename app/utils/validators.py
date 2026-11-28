"""Server-side validation helpers. Every form is validated here, never only in the browser."""
import re
from datetime import date, datetime

from email_validator import EmailNotValidError, validate_email

PHONE_RE = re.compile(r"^\+?[0-9][0-9\s-]{6,17}$")


def clean(value, max_len=None):
    value = (value or "").strip()
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
    return value[:max_len] if max_len else value


def valid_email(value):
    try:
        return validate_email(value, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return None


def valid_phone(value):
    return bool(PHONE_RE.match(value or ""))


def password_problems(pw):
    problems = []
    if len(pw or "") < 8:
        problems.append("at least 8 characters")
    if not re.search(r"[a-z]", pw or ""):
        problems.append("a lowercase letter")
    if not re.search(r"[A-Z]", pw or ""):
        problems.append("an uppercase letter")
    if not re.search(r"\d", pw or ""):
        problems.append("a number")
    if not re.search(r"[^A-Za-z0-9]", pw or ""):
        problems.append("a special character")
    return problems


def parse_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_time(value):
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime((value or "").strip(), fmt).time()
        except ValueError:
            continue
    return None


def parse_datetime(value):
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime((value or "").strip(), fmt)
        except ValueError:
            continue
    return None


def parse_number(value, lo, hi, integer=False):
    """Return (number|None, error|None). Empty input is allowed -> (None, None)."""
    value = (value or "").strip()
    if value == "":
        return None, None
    try:
        num = int(value) if integer else float(value)
    except ValueError:
        return None, "must be a number"
    if not lo <= num <= hi:
        return None, f"must be between {lo} and {hi}"
    return num, None


def valid_dob(d):
    return d is not None and date(1900, 1, 1) <= d <= date.today()


def safe_next(target):
    """Only allow local redirects."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None
