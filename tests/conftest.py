import io
import os
from datetime import date, time, timedelta

import pytest

os.environ.setdefault("APP_ENV", "testing")


def _missing_requirements():
    """Packages listed in requirements-dev.txt (and the files it includes) that are not installed.

    A stale virtual environment otherwise shows up as a dozen unrelated-looking test failures
    (e.g. every symptom test failing with ModuleNotFoundError when one new package is missing)."""
    import re
    from importlib import metadata
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    missing, seen = [], set()

    def read(name):
        if name in seen:
            return
        seen.add(name)
        for line in (root / name).read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("-r "):
                read(line[3:].strip())
                continue
            dist = re.split(r"[\[<>=!~;\s]", line, maxsplit=1)[0]
            if dist.lower() == "gunicorn" and os.name == "nt":
                continue  # gunicorn does not install on Windows and is only used in production
            try:
                metadata.version(dist)
            except metadata.PackageNotFoundError:
                missing.append(dist)

    read("requirements-dev.txt")
    return missing


def pytest_sessionstart(session):
    missing = _missing_requirements()
    if missing:
        pytest.exit("Your environment is out of date - missing: " + ", ".join(missing) +
                    ".\nRun:  uv pip install -r requirements-dev.txt   (or pip install -r requirements-dev.txt)", returncode=4)
# Tests must never use real credentials from .env: no live AI calls, no Supabase Storage.
# (load_dotenv never overrides variables that are already set, even to "".)
os.environ["GEMINI_API_KEY"] = ""
os.environ["SUPABASE_SECRET_KEY"] = ""
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""

from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Doctor, DoctorAvailability, Specialization, User  # noqa: E402
from app.utils.timeutil import local_today  # noqa: E402

PW = "Str0ng!Pass"


@pytest.fixture()
def app(tmp_path):
    from config import TestingConfig
    TestingConfig.UPLOAD_FOLDER = str(tmp_path / "uploads")
    application = create_app("testing")

    @application.before_request
    def _fresh_login_cache():
        # The fixture keeps one app context open so tests can use the DB directly; in production every
        # request has its own context. Clear Flask-Login's per-context user cache to mimic that.
        from flask import g
        g.pop("_login_user", None)

    with application.app_context():
        db.drop_all()
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def make_user(email, role="patient", name="Test User", password=PW):
    u = User(full_name=name, email=email, phone="+91 98765 43210", date_of_birth=date(1992, 3, 4), role=role)
    u.set_password(password)
    u.ensure_related()
    db.session.add(u)
    db.session.commit()
    return u


def login(client, email, password=PW):
    return client.post("/login", data={"email": email, "password": password})


def next_weekday(weekday):
    d = local_today() + timedelta(days=1)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return d


@pytest.fixture()
def doctor(app):
    spec = Specialization(name="General Medicine")
    db.session.add(spec)
    user = make_user("doc@example.com", "doctor", "Dr. Test Doctor")
    doc = Doctor(user=user, specialization=spec, qualifications="MBBS (test)", experience_years=5,
                 consultation_fee=500, location="Test Clinic", is_sample=True)
    for wd in range(7):
        doc.availability.append(DoctorAvailability(weekday=wd, start_time=time(9), end_time=time(12), slot_minutes=30))
    db.session.add(doc)
    db.session.commit()
    return doc


@pytest.fixture()
def patient(app):
    return make_user("pat@example.com", "patient", "Pat Ient")


@pytest.fixture()
def patient2(app):
    return make_user("pat2@example.com", "patient", "Second Patient")


@pytest.fixture()
def admin(app):
    return make_user("admin@example.com", "admin", "Admin User")


@pytest.fixture()
def pclient(app, patient):
    c = app.test_client()
    assert login(c, patient.email).status_code == 302
    return c


@pytest.fixture()
def dataset(app):
    """A small in-database symptom dataset (the production one is imported
    from the bundled CSV with `flask import-symptom-dataset`)."""
    from app.extensions import db
    from app.models import DatasetRecord, DatasetRecordSymptom, Disease, Symptom
    import hashlib

    def rec(disease, symptom_list):
        ids = sorted(s.id for s in symptom_list)
        fp = hashlib.sha1(f"{disease.id}:{','.join(map(str, ids))}".encode()).hexdigest()
        r = DatasetRecord(disease_id=disease.id, fingerprint=fp)
        db.session.add(r)
        db.session.flush()
        db.session.execute(DatasetRecordSymptom.__table__.insert(),
                            [{"record_id": r.id, "symptom_id": i} for i in ids])

    syms = [Symptom(name=n) for n in ("fever", "headache", "foot or toe pain", "cough")]
    db.session.add_all(syms)
    db.session.flush()
    dis = [Disease(name="dengue"), Disease(name="migraine")]
    db.session.add_all(dis)
    db.session.flush()
    rec(dis[0], [syms[0], syms[2]])   # dengue: fever + foot or toe pain
    rec(dis[0], [syms[0]])           # dengue: fever
    rec(dis[1], [syms[1]])           # migraine: headache
    db.session.commit()
    return {"symptoms": syms, "diseases": dis}


# ---- OCR fixture files -------------------------------------------------------
LAB_LINES = ["CITY DIAGNOSTICS LABORATORY", "Patient: Test Person", "COMPLETE BLOOD COUNT",
             "Test Result Unit Reference",
             "Hemoglobin 11.2 g/dL 13.0 - 17.0",
             "Fasting Blood Sugar 126 mg/dL 70 - 100",
             "Total Cholesterol 180 mg/dL < 200"]


FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # Linux
    "/System/Library/Fonts/Supplemental/Arial.ttf",      # macOS
    "/System/Library/Fonts/Helvetica.ttc",               # macOS
    "C:\\Windows\\Fonts\\arial.ttf",                     # Windows
]


def _load_font(size):
    from PIL import ImageFont
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _lab_image(width=1700, height=1000, size=44):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    font = _load_font(size)
    y = 40
    for line in LAB_LINES:
        d.text((60, y), line, fill="black", font=font)
        y += size + 40
    return img


@pytest.fixture()
def lab_png():
    buf = io.BytesIO()
    _lab_image().save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def lab_jpg():
    buf = io.BytesIO()
    _lab_image().save(buf, "JPEG", quality=90)
    return buf.getvalue()


@pytest.fixture()
def digital_pdf():
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in LAB_LINES:
        page.insert_text((72, y), line, fontsize=12)
        y += 24
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture()
def scanned_pdf(lab_png):
    """A PDF whose only content is a picture of the text (no text layer)."""
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(20, 20, 575, 360), stream=lab_png)
    data = doc.tobytes()
    doc.close()
    return data
