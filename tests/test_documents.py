"""End-to-end document tests for every document type in the project specification (section 9).

All fixtures are generated at runtime (real PDFs via PyMuPDF, real images via Pillow) and
go through the real pipeline: signature check -> text layer / Tesseract OCR -> medical
validation -> classification -> category parser -> database. No OCR output is canned.
"""
import io

import pytest
from PIL import Image, ImageDraw, ImageFilter

from app.extensions import db
from app.models import AuditLog, MedicalReport
from app.services import ocr_service as ocr
from app.services.parsers import lab
from app.services.parsers.common import extract_report_date
from app.services.parsers.prescription import parse_medicine_line
from .conftest import _load_font, login, make_user

# ---------------------------------------------------------------- fixtures
BLOOD = """CITY DIAGNOSTICS LABORATORY
Patient Name: Asha Verma          Age: 34 Years   Sex: F
Reported on: 14/03/2025
COMPLETE BLOOD COUNT
Test Result Unit Reference Range
Hemoglobin 11.2 g/dL 12.0 - 15.5
Total WBC Count 7,800 /cumm 4,000 - 11,000
Platelet Count 1.2 lakhs/cumm 1.5 - 4.5
Fasting Blood Sugar 126 mg/dL 70 - 100
Vitamin B12 250 pg/mL
"""
URINE = """SRL DIAGNOSTICS
Patient Name: Asha Verma
Sample collected: 14-03-2025
ROUTINE URINE EXAMINATION
Colour Pale Yellow Pale Yellow
Appearance Turbid Clear
Specific Gravity 1.020 1.005 - 1.030
pH 6.0 4.6 - 8.0
Protein Trace Nil
Glucose Nil Nil
Pus Cells 8-10 /hpf 0-5
Epithelial Cells Few /hpf Few
"""
COMBINED = BLOOD + "\nURINE ROUTINE EXAMINATION\nProtein Trace Nil\nPus Cells 2-4 /hpf 0-5\n"
XRAY = """CITY HOSPITAL – DEPARTMENT OF RADIOLOGY
Patient Name: Ravi Kumar
Date: 02/02/2025
X-Ray Chest PA View
Findings:
Both lung fields are clear.
Cardiac silhouette is within normal limits.
Impression: No active pulmonary disease.
Dr. A. Mehta, Radiologist
"""
ULTRASOUND = """SUNRISE IMAGING CENTRE
Patient Name: Meena Iyer
Study Date: 10 Jan 2025
Examination: USG Whole Abdomen
Findings: Liver is normal in size with increased echotexture.
Gall bladder is well distended. No calculi.
Impression: Grade I fatty liver.
Recommendation: Clinical correlation.
"""
MRI = """NEURO SCAN CENTRE
Patient Name: Arjun Rao
Report date: 05-02-2025
MRI Brain Plain and Contrast
Clinical History: Headache for 2 weeks.
Findings: No intracranial space occupying lesion. Ventricles normal.
Impression: Normal MRI study of the brain.
"""
CT = """CITY HOSPITAL
Patient Name: Arjun Rao
Date: 06-02-2025
CT Scan Abdomen with contrast
Findings: Small 4 mm calculus in the right kidney.
Impression: Right renal calculus.
"""
PRESCRIPTION = """Dr. Kavya Reddy MBBS, MD
City Clinic, Hyderabad
Patient Name: Sunil Das
Date: 12-03-2025
Diagnosis: Acute bronchitis
1. Tab Azithromycin 500 mg OD x 3 days after food
2. Syp Ambroxol 5 ml TDS x 5 days
3. Tab Paracetamol 650 mg SOS
Advice: Plenty of warm fluids.
Follow up: after 5 days
"""
DISCHARGE = """CITY HOSPITAL
Discharge Summary
Patient Name: Lata Joshi   Age / Gender: 58 / F
Date of Admission: 01-03-2025   DOD: 05-03-2025
Final Diagnosis: Acute gastroenteritis with dehydration
Chief Complaints:
Loose stools and vomiting for 2 days.
Procedures Performed:
IV cannulation and fluid resuscitation.
Treatment Given:
IV fluids, antiemetics and oral rehydration.
Condition at Discharge: Stable
Discharge Medications
1. Tab Ondansetron 4 mg BD x 2 days
2. ORS sachet 1 sachet after every loose stool
Advice on Discharge: Light diet for 3 days.
Follow up: Review in OPD after 1 week
"""
RESUME = """John Doe
Curriculum Vitae
Email: john@example.com
Work Experience
Intern, Cardiology Department, City Hospital (2023-2024)
Skills: Python, SQL, team management
"""
IDCARD = """GOVERNMENT OF INDIA
Identity Card
Name: John Doe
Date of Birth: 01-01-1990
Aadhaar No: XXXX XXXX 1234
"""

SIX = ("Blood Test", "Urine Test", "Imaging", "Radiology", "Prescription", "Discharge Summary")


def text_pdf(text):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    y = 60
    for line in text.split("\n"):
        page.insert_text((50, y), line, fontsize=11)
        y += 20
    data = doc.tobytes()
    doc.close()
    return data


def text_image(text, font_path=None, size=40, blur=0):
    from PIL import ImageFont
    font = ImageFont.truetype(font_path, size) if font_path else _load_font(size)
    lines = text.split("\n")
    img = Image.new("RGB", (1800, 120 + len(lines) * (size + 30)), "white")
    d = ImageDraw.Draw(img)
    y = 50
    for line in lines:
        d.text((60, y), line, fill="black", font=font)
        y += size + 30
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def upload(client, data, name, category="", use_ai=False):
    form = {"file": (io.BytesIO(data), name), "category": category}
    if use_ai:
        form["use_ai"] = "1"
    return client.post("/reports/upload", data=form, content_type="multipart/form-data",
                       headers={"X-Requested-With": "XMLHttpRequest"})


def only_report():
    return MedicalReport.query.one()


def by_name(report):
    return {r.test_name: r for r in report.results}


# ---------------------------------------------------------------- 1. blood test
def test_1_blood_report_statuses_units_and_review(pclient):
    r = upload(pclient, text_pdf(BLOOD), "cbc.pdf")
    assert r.get_json()["ok"], r.get_json()
    rep = only_report()
    assert rep.category == "Blood Test" and rep.patient_name == "Asha Verma" and not rep.name_needs_review
    assert rep.report_date.isoformat() == "2025-03-14"
    v = by_name(rep)
    assert v["Hemoglobin"].flag == "low" and v["Hemoglobin"].unit == "g/dL"
    assert v["Total WBC Count"].flag == "normal" and v["Total WBC Count"].value == "7,800"   # original formatting kept
    assert v["Fasting Blood Sugar"].flag == "high"
    b12 = v["Vitamin B12"]
    assert b12.flag is None and "no reference range" in b12.review_reason        # never "not assessed", never invented
    page = pclient.get(f"/reports/{rep.id}").data
    assert b"LOW" in page and b"HIGH" in page and b"IN RANGE" in page and b"NEEDS REVIEW" in page
    assert b"not assessed" not in page.lower()


# ---------------------------------------------------------------- 2. urine test
def test_2_urine_report_qualitative_and_microscopy(pclient):
    assert upload(pclient, text_pdf(URINE), "urine.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Urine Test" and rep.patient_name == "Asha Verma"
    v = by_name(rep)
    assert v["Colour"].flag == "normal"
    assert v["Appearance"].flag == "abnormal"            # turbid where clear is expected
    assert v["Protein"].flag == "abnormal"               # trace where nil is expected
    assert v["Glucose"].flag == "normal"
    assert v["Specific Gravity"].flag == "normal" and v["pH"].flag == "normal"
    assert v["Pus Cells"].value == "8-10" and v["Pus Cells"].flag == "high"
    assert all(x.section == "Urine Test" for x in rep.results)


def test_combined_blood_and_urine_report_keeps_sections_separate(pclient):
    assert upload(pclient, text_pdf(COMBINED), "combined.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Blood Test" and "Urine Test" in rep.structured_data.get("also_contains", [])
    sections = {x.test_name: x.section for x in rep.results}
    assert sections["Hemoglobin"] == "Blood Test" and sections["Protein"] == "Urine Test"
    assert len([x for x in rep.results if x.test_name == "Hemoglobin"]) == 1        # no duplicates


# ---------------------------------------------------------------- 3-5. radiology / imaging
@pytest.mark.parametrize("text,category,modality,body", [
    (XRAY, "Radiology", "X-ray", "chest"),
    (ULTRASOUND, "Imaging", "Ultrasound", "abdomen"),
    (MRI, "Imaging", "MRI", "brain"),
    (CT, "Imaging", "CT scan", "abdomen"),
])
def test_3_4_5_imaging_and_radiology(pclient, text, category, modality, body):
    assert upload(pclient, text_pdf(text), "scan.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == category
    f = rep.structured_data["fields"]
    assert modality in f["imaging_type"] and body in f["body_part"]
    assert f.get("findings") and f.get("impression")
    assert rep.patient_name and rep.report_date


def test_xray_findings_span_multiple_lines(pclient):
    upload(pclient, text_pdf(XRAY), "xray.pdf")
    f = only_report().structured_data["fields"]
    assert "lung fields are clear" in f["findings"] and "Cardiac silhouette" in f["findings"]
    assert "Radiologist" not in f["findings"]          # signature is not part of the findings


# ---------------------------------------------------------------- 6. prescription
def test_6_prescription_structured_medicines(pclient):
    assert upload(pclient, text_pdf(PRESCRIPTION), "rx.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Prescription" and rep.patient_name == "Sunil Das"
    s = rep.structured_data
    assert s["fields"]["doctor"].startswith("Dr. Kavya Reddy")
    meds = {m["name"]: m for m in s["medicines"]}
    az = meds["Azithromycin"]
    assert az["form"] == "Tab" and az["strength"] == "500 mg" and az["frequency"] == "OD" and az["duration"] == "3 days"
    assert az["instructions"] == "after food"
    assert meds["Ambroxol"]["dosage"] == "5 ml" and meds["Ambroxol"]["frequency"] == "TDS"
    para = meds["Paracetamol"]
    assert para["frequency"] == "SOS" and para["duration"] is None and "duration" in para["missing"]   # not invented
    assert para["route"] is None                         # route is only shown when written


def test_medicine_line_parser_never_invents():
    assert parse_medicine_line("Patient Name: Sunil Das") is None
    assert parse_medicine_line("Diagnosis: Acute bronchitis") is None
    m = parse_medicine_line("Cap Omeprazole 20 mg 1-0-0 before breakfast x 2 weeks orally", 45, 60)
    assert m["name"] == "Omeprazole" and m["frequency"] == "1-0-0" and m["duration"] == "2 weeks"
    assert m["route"] == "orally" and m["needs_verification"] is True     # low confidence -> verify


# ---------------------------------------------------------------- 7. discharge summary
def test_7_discharge_summary_sections_and_medicines(pclient):
    assert upload(pclient, text_pdf(DISCHARGE), "ds.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Discharge Summary" and rep.patient_name == "Lata Joshi"
    f = rep.structured_data["fields"]
    assert f["hospital_name"] == "CITY HOSPITAL"
    assert f["admission_date"] == "01-03-2025" and f["discharge_date"] == "05-03-2025"
    assert "gastroenteritis" in f["diagnosis"].lower()
    assert "Loose stools" in f["history_reason"]
    assert "IV cannulation" in f["procedures"]
    assert "IV fluids" in f["treatment_given"]
    assert "Review in OPD" in f["follow_up"] and "Light diet" in f["discharge_advice"]
    assert rep.report_date.isoformat() == "2025-03-05"   # discharge date is the report date
    assert any(m["name"] == "Ondansetron" for m in rep.structured_data["medicines"])


# ---------------------------------------------------------------- 8. handwritten prescription
def test_8_handwritten_prescription_is_flagged_not_invented(pclient):
    import os
    font = next((p for p in ("/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
                             "/System/Library/Fonts/Noteworthy.ttc") if os.path.exists(p)), None)
    if font is None:
        pytest.skip("no handwriting-style font available on this machine")
    r = upload(pclient, text_image(PRESCRIPTION, font, size=46), "handwritten.png")
    body = r.get_json()
    if r.status_code == 422:
        # unreadable handwriting: refused with guidance, nothing stored, nothing guessed
        assert MedicalReport.query.count() == 0 and body["error"]
        return
    rep = only_report()
    assert rep.category in SIX + ("Other",)
    meds = (rep.structured_data or {}).get("medicines", [])
    for m in meds:            # every medicine shown is literally present in the OCR text
        assert m["name"].split()[0].lower() in rep.extracted_text.lower()
    if rep.mean_confidence is not None and rep.mean_confidence < 60:
        assert rep.review_notes


def test_handwritten_prescription_with_opt_in_ai_is_marked_for_verification(pclient, monkeypatch):
    from app.services import ai_document_service as ai
    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "read_document", lambda data, mime: ai._clean_result({
        "is_medical_document": True, "document_type": "Prescription", "patient_name": "Sunil Das",
        "report_date": "12-03-2025", "doctor_name": "Dr. Kavya Reddy", "hospital_name": "",
        "tests": [], "fields": {},
        "medicines": [{"name": "Azithromycin", "strength": "500 mg", "dosage": "", "frequency": "OD",
                       "duration": "3 days", "route": "", "instructions": "after food", "legible": False}]}))
    scribble = Image.new("RGB", (900, 500), "white")
    d = ImageDraw.Draw(scribble)
    for i in range(0, 900, 7):                       # unreadable scribbles: no OCR text
        d.arc((i, 200, i + 40, 260), 0, 180, fill="black", width=2)
    buf = io.BytesIO()
    scribble.save(buf, "PNG")
    r = upload(pclient, buf.getvalue(), "scribble.png", use_ai=True)
    assert r.get_json()["ok"], r.get_json()
    rep = only_report()
    assert rep.ai_assisted and rep.category == "Prescription"
    assert rep.name_needs_review                          # AI-read name must be confirmed
    med = rep.structured_data["medicines"][0]
    assert med["source"] == "ai" and med["needs_verification"] and med["dosage"] is None
    page = pclient.get(f"/reports/{rep.id}").data
    assert b"AI-read" in page and b"Verify" in page


def test_ai_is_not_used_for_clear_documents_without_opt_in(pclient, monkeypatch):
    from app.services import ai_document_service as ai
    called = []
    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "read_document", lambda *a: called.append(1))
    upload(pclient, text_pdf(BLOOD), "cbc.pdf")            # checkbox not ticked
    assert not called and not only_report().ai_assisted


# ---------------------------------------------------------------- 9. blurry report
def test_9_blurry_report_values_are_never_fabricated(pclient):
    r = upload(pclient, text_image(BLOOD, blur=1.6), "blurry.png")
    if r.status_code == 422:
        assert MedicalReport.query.count() == 0
        return
    rep = only_report()
    text = rep.extracted_text
    for x in rep.results:
        assert x.value in text                             # every value was actually read
        if x.low_confidence:
            assert x.flag is None and "low OCR confidence" in x.review_reason
        if x.flag is None:
            assert x.review_reason


def test_very_blurry_report_is_refused_or_flagged(pclient):
    r = upload(pclient, text_image(BLOOD, blur=6), "unreadable.png")
    if r.status_code == 422:
        assert MedicalReport.query.count() == 0 and r.get_json()["error"]
    else:
        assert only_report().review_notes


# ---------------------------------------------------------------- 10-12. invalid documents
@pytest.mark.parametrize("make", [
    lambda: text_pdf(RESUME),                       # 10 resume (PDF)
    lambda: text_image(RESUME),                     # 10 resume (photo/scan)
    lambda: text_image(IDCARD),                     # 11 identity card
])
def test_10_11_resume_and_id_card_rejected(pclient, make):
    data = make()
    r = upload(pclient, data, "file.pdf" if data.startswith(b"%PDF") else "file.png")
    assert r.status_code == 422
    assert r.get_json()["error"] == ocr.NOT_MEDICAL_MESSAGE
    assert MedicalReport.query.count() == 0
    assert AuditLog.query.filter_by(action="report.rejected").count() == 1


def test_12_random_photo_rejected(pclient):
    import random
    rnd = random.Random(7)
    img = Image.new("RGB", (1200, 800))
    d = ImageDraw.Draw(img)
    for _ in range(300):                             # a "photo": random coloured shapes, no text
        x, y = rnd.randrange(1200), rnd.randrange(800)
        d.ellipse((x, y, x + rnd.randrange(20, 160), y + rnd.randrange(20, 160)),
                  fill=(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    r = upload(pclient, buf.getvalue(), "holiday.jpg")
    assert r.status_code == 422 and MedicalReport.query.count() == 0


def test_rejected_files_are_never_stored(app, pclient):
    import os
    upload(pclient, text_pdf(RESUME), "resume.pdf")
    folder = app.config["UPLOAD_FOLDER"]
    stored = [f for _, _, files in os.walk(folder) for f in files]
    assert stored == []


# ---------------------------------------------------------------- category isolation
def test_each_category_page_shows_only_its_own_reports(pclient):
    docs = {"Blood Test": BLOOD, "Urine Test": URINE, "Imaging": ULTRASOUND, "Radiology": XRAY,
            "Prescription": PRESCRIPTION, "Discharge Summary": DISCHARGE}
    for cat, text in docs.items():
        assert upload(pclient, text_pdf(text), f"{cat.replace(' ', '_').lower()}.pdf").get_json()["ok"]
    assert {r.category for r in MedicalReport.query} == set(SIX)
    for cat in SIX:
        page = pclient.get(f"/reports/?category={cat}").data.decode()
        mine = f"{cat.replace(' ', '_').lower()}.pdf"
        assert mine in page
        for other in SIX:
            if other != cat:
                assert f"{other.replace(' ', '_').lower()}.pdf" not in page, (cat, other)


def test_users_cannot_access_each_others_reports(app, pclient):
    upload(pclient, text_pdf(BLOOD), "mine.pdf")
    rep = only_report()
    make_user("other@example.com")
    other = app.test_client()
    login(other, "other@example.com")
    for url in (f"/reports/{rep.id}", f"/reports/{rep.id}/file"):
        assert other.get(url).status_code == 404
    for url in (f"/reports/{rep.id}/rescan", f"/reports/{rep.id}/delete", f"/reports/{rep.id}/text"):
        assert other.post(url).status_code == 404
    assert b"mine.pdf" not in other.get("/reports/").data


def test_change_category_rereads_details(pclient):
    upload(pclient, text_pdf(PRESCRIPTION), "rx.pdf")
    rep = only_report()
    pclient.post(f"/reports/{rep.id}/meta", data={"category": "Discharge Summary"})
    db.session.refresh(rep)
    assert rep.category == "Discharge Summary" and rep.category_confidence is None
    assert rep.structured_data["category"] == "Discharge Summary"


def test_confirm_patient_name(pclient):
    upload(pclient, text_pdf(BLOOD.replace("Patient Name: Asha Verma", "Asha Verma")), "noname.pdf")
    rep = only_report()
    assert rep.patient_name is None and rep.name_needs_review
    assert any("Patient name" in n for n in rep.review_notes)
    pclient.post(f"/reports/{rep.id}/meta", data={"confirm_name": "1", "patient_name": "Asha Verma"})
    db.session.refresh(rep)
    assert rep.patient_name == "Asha Verma" and not rep.name_needs_review


def test_rescan_never_destroys_accepted_data(pclient, monkeypatch):
    upload(pclient, text_pdf(BLOOD), "cbc.pdf")
    rep = only_report()
    before = len(rep.results)
    monkeypatch.setattr(ocr, "analyse_document", lambda *a, **k: {"status": "rejected", "error": "x"})
    pclient.post(f"/reports/{rep.id}/rescan")
    db.session.refresh(rep)
    assert len(rep.results) == before and rep.category == "Blood Test"


# ---------------------------------------------------------------- helpers
def test_report_dates_are_read_not_guessed():
    assert extract_report_date("Reported on: 14/03/2025")[0].isoformat() == "2025-03-14"
    assert extract_report_date("Study Date: 10 Jan 2025")[0].isoformat() == "2025-01-10"
    assert extract_report_date("Hemoglobin 11.2 g/dL") == (None, None)
    d, raw = extract_report_date("Date: 31/02/2025")          # impossible date -> kept as printed, not fixed
    assert d is None and raw == "31/02/2025"


def test_qualitative_flags():
    assert lab._qualitative_flag("Nil", "Nil") == "normal"
    assert lab._qualitative_flag("Positive", "Negative") == "abnormal"
    assert lab._qualitative_flag("Turbid", "Clear") == "abnormal"
    assert lab._qualitative_flag("Yellow", "") is None


def test_every_category_detail_page_renders(pclient):
    for name, text in (("b", BLOOD), ("u", URINE), ("x", XRAY), ("us", ULTRASOUND), ("rx", PRESCRIPTION), ("ds", DISCHARGE)):
        assert upload(pclient, text_pdf(text), f"{name}.pdf").get_json()["ok"]
    for rep in MedicalReport.query:
        page = pclient.get(f"/reports/{rep.id}")
        assert page.status_code == 200, rep.category
        assert rep.patient_name.encode() in page.data
    assert pclient.get("/reports/").status_code == 200


def test_ocr_and_ai_disagreement_on_name_requires_confirmation(pclient, monkeypatch):
    from app.services import ai_document_service as ai
    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "read_document", lambda data, mime: ai._clean_result({
        "is_medical_document": True, "document_type": "Prescription", "patient_name": "Sunil Dass",
        "medicines": [{"name": "Azithromycin", "strength": "500 mg", "frequency": "OD", "duration": "3 days"}]}))
    upload(pclient, text_pdf(PRESCRIPTION.replace("Tab Paracetamol 650 mg SOS", "Tab Paracetamol 65O wg 5OS")), "rx.pdf", use_ai=True)
    rep = only_report()
    assert rep.patient_name == "Sunil Das" and rep.name_needs_review         # OCR value kept, flagged
    assert any("Sunil Dass" in n for n in rep.review_notes)                  # both readings shown
    assert rep.structured_data.get("ai_medicines")                           # comparison, not a merge
    assert all(m["source"] == "ocr" for m in rep.structured_data["medicines"])



# ---------------------------------------------------------------- OCR -> AI routing
def _fake_ai(monkeypatch, reading, calls):
    from app.services import ai_document_service as ai
    monkeypatch.setattr(ai, "available", lambda: True)

    def read(data, mime):
        calls.append(mime)
        return ai._clean_result(reading)
    monkeypatch.setattr(ai, "read_document", read)


def test_low_confidence_scan_is_also_read_by_ai_automatically(app, pclient, monkeypatch):
    calls = []
    app.config["AI_ESCALATE_CONFIDENCE"] = 101          # treat every Tesseract read as low confidence
    _fake_ai(monkeypatch, {"is_medical_document": True, "document_type": "Blood Test", "patient_name": "Asha Verma"}, calls)
    assert upload(pclient, text_image(BLOOD), "scan.png").get_json()["ok"]
    rep = only_report()
    assert calls and rep.ai_assisted
    assert any("hard to read, so AI" in n for n in rep.review_notes)
    assert all(r.source == "ocr" for r in rep.results)            # OCR values kept; AI only fills gaps


def test_server_without_local_ocr_reads_scans_with_ai(app, pclient, monkeypatch):
    calls = []
    app.config["OCR_ENGINE"] = "ai"                            # what a Vercel deployment does
    _fake_ai(monkeypatch, {"is_medical_document": True, "document_type": "Blood Test", "transcript": BLOOD}, calls)
    assert upload(pclient, text_image(BLOOD), "scan.png").get_json()["ok"]
    rep = only_report()
    assert calls and rep.ocr_method == "ai" and rep.category == "Blood Test"
    v = by_name(rep)
    assert v["Hemoglobin"].flag == "low" and v["Hemoglobin"].source == "ai"   # status computed locally from the transcript
    assert all("read by AI" in r.review_reason for r in rep.results)
    assert rep.name_needs_review and any("read by AI" in n for n in rep.review_notes)


def test_server_without_local_ocr_or_ai_refuses_scans_cleanly(app, pclient):
    app.config["OCR_ENGINE"] = "ai"
    r = upload(pclient, text_image(BLOOD), "scan.png")
    assert r.status_code == 503 and "Nothing was saved" in r.get_json()["error"]
    assert upload(pclient, text_pdf(BLOOD), "digital.pdf").get_json()["ok"]   # digital PDFs never need OCR


def test_ai_transcript_of_non_medical_file_is_still_rejected(app, pclient, monkeypatch):
    calls = []
    app.config["OCR_ENGINE"] = "ai"
    _fake_ai(monkeypatch, {"is_medical_document": False, "document_type": "", "transcript": RESUME}, calls)
    r = upload(pclient, text_image(RESUME), "cv.png")
    assert r.status_code == 422 and MedicalReport.query.count() == 0


# ---------------------------------------------------------------- 5. MRI and CT (dedicated)
MRI_KNEE = """CITY IMAGING CENTRE
Patient Name: Ravi Kumar          Age: 41 Years
Study Date: 18/02/2025
Examination: MRI Right Knee (plain)
Clinical History: Twisting injury, pain and swelling for 3 weeks.
Technique: Multiplanar multisequence MR imaging.
Comparison: X-ray of the right knee dated 02/02/2025.
Findings: Horizontal tear of the posterior horn of the medial meniscus.
Mild joint effusion. Cruciate ligaments are intact.
Impression: Medial meniscus tear with mild effusion.
Dr. P. Nair, Radiologist
"""
CT_CHEST = """METRO SCANS
Patient Name: Lata Joshi
Report Date: 21-02-2025
Examination: HRCT Chest
Clinical History: Persistent cough and breathlessness.
Findings: Patchy ground glass opacities in both lower lobes.
No pleural effusion. Mediastinum is normal.
Impression: Bilateral lower lobe ground glass opacities, likely infective.
Recommendation: Clinical and laboratory correlation.
"""


def test_5a_mri_report_fields_and_category(pclient):
    assert upload(pclient, text_pdf(MRI_KNEE), "mri-knee.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Imaging"                      # an X-ray mentioned as comparison does not make it Radiology
    f = rep.structured_data["fields"]
    assert "MRI" in f["imaging_type"] and "knee" in f["body_part"]
    assert f["examination"] == "MRI Right Knee (plain)"
    assert "Twisting injury" in f["clinical_history"] and "Multiplanar" in f["technique"]
    assert "medial meniscus" in f["findings"] and "Cruciate ligaments are intact" in f["findings"]   # multi-line findings
    assert f["impression"] == "Medial meniscus tear with mild effusion."
    assert "Radiologist" not in f["impression"]
    assert rep.patient_name == "Ravi Kumar" and rep.report_date.isoformat() == "2025-02-18"
    assert rep.results == [] and not rep.review_notes      # nothing missing, nothing invented
    page = pclient.get(f"/reports/{rep.id}").data
    assert b"Medial meniscus tear" in page and b"does not analyse the scan image" in page


def test_5b_ct_report_fields_and_category(pclient):
    assert upload(pclient, text_pdf(CT_CHEST), "ct-chest.pdf").get_json()["ok"]
    rep = only_report()
    assert rep.category == "Imaging"
    f = rep.structured_data["fields"]
    assert "CT scan" in f["imaging_type"] and "chest" in f["body_part"]
    assert "ground glass opacities" in f["findings"] and "Mediastinum is normal" in f["findings"]
    assert f["impression"].startswith("Bilateral lower lobe ground glass")
    assert "laboratory correlation" in f["observations"]
    assert rep.patient_name == "Lata Joshi" and rep.report_date.isoformat() == "2025-02-21"


@pytest.mark.parametrize("text,name,modality,body", [(MRI_KNEE, "mri.png", "MRI", "knee"), (CT_CHEST, "ct.jpg", "CT scan", "chest")])
def test_5c_scanned_mri_and_ct_read_by_ocr(pclient, text, name, modality, body):
    import io as _io
    png = text_image(text, size=38)
    if name.endswith(".jpg"):
        img = Image.open(_io.BytesIO(png)).convert("RGB"); buf = _io.BytesIO(); img.save(buf, "JPEG", quality=90); png = buf.getvalue()
    assert upload(pclient, png, name).get_json()["ok"]
    rep = only_report()
    assert rep.ocr_method == "ocr" and rep.mean_confidence and rep.category == "Imaging"
    f = rep.structured_data["fields"]
    assert modality in f["imaging_type"] and body in f["body_part"] and f.get("impression")


def test_5d_mri_and_ct_never_appear_under_radiology(pclient):
    upload(pclient, text_pdf(MRI_KNEE), "mri-knee.pdf")
    upload(pclient, text_pdf(CT_CHEST), "ct-chest.pdf")
    upload(pclient, text_pdf(XRAY), "xray.pdf")
    imaging = pclient.get("/reports/?category=Imaging").data
    radiology = pclient.get("/reports/?category=Radiology").data
    assert b"mri-knee.pdf" in imaging and b"ct-chest.pdf" in imaging and b"xray.pdf" not in imaging
    assert b"xray.pdf" in radiology and b"mri-knee.pdf" not in radiology and b"ct-chest.pdf" not in radiology


def test_5e_discharge_summary_mentioning_ct_is_still_a_discharge_summary(pclient):
    text = DISCHARGE.replace("Treatment Given:", "Investigations:\nCT scan abdomen done - normal study.\nImpression: no surgical cause.\nTreatment Given:")
    assert upload(pclient, text_pdf(text), "ds-with-ct.pdf").get_json()["ok"]
    assert only_report().category == "Discharge Summary"
