"""Document auto-classification, medical-document validation, patient-name
extraction and the six-category report pipeline."""
import io

import pytest

from app.models import MedicalReport
from app.services import classification_service as clf
from app.services import ocr_service as ocr


BLOOD = """CITY DIAGNOSTICS LABORATORY
Patient: Test Person
COMPLETE BLOOD COUNT
Test Result Unit Reference
Hemoglobin 11.2 g/dL 13.0 - 17.0
Fasting Blood Sugar 126 mg/dL 70 - 100
"""

URINE = """SRL DIAGNOSTICS
Patient: Test Person
Routine Urine Examination
Pus Cells 2-4 /HPF
Epithelial Cells Few /HPF
Albumin Nil
Sugar Nil
Specific Gravity 1.020
"""

XRAY = """City Hospital
Department of Radiology
Patient Name: Test Person
X-Ray Chest PA View
Findings: Both lung fields are clear. Cardiac size appears normal.
Impression: No active disease in chest.
"""

USG = """Apollo Diagnostics
Patient Name: Test Person
Ultrasound - USG Abdomen
Findings: Liver normal in size and echotexture.
Impression: Normal abdominal ultrasound.
"""

RX = """City Clinic
Prescription
Patient Name: Test Person
Consultant: Dr. Sample Kumar
Date: 12-03-2025
Diagnosis: Acute bronchitis
1. Tablet Azithromycin 500 mg once a day x 3 days
2. Syrup Ambroxol 2 tsp three times a day x 5 days
Instructions: Take after food. Plenty of fluids.
"""

DISCHARGE = """City Hospital
Discharge Summary
Patient Name: Test Person
Date of Admission: 01-03-2025
DOD: 05-03-2025
Provisional Diagnosis: Acute gastroenteritis
Condition at Discharge: Improved
Advice on Discharge: Light diet for 3 days
Discharge Medications
1. Tablet Ondansetron 4 mg BD x 2 days
"""

RESUME = """John Doe
Curriculum Vitae
Email: john@example.com
Work Experience
Intern, Cardiology Department, City Hospital (2023-2024)
Skills: Python, SQL, team management
Education
B.Tech Computer Science
"""

IDCARD = """Government of India
Identity Card
Name: John Doe
Date of Birth: 01-01-1990
Aadhaar No: XXXX XXXX 1234
Address: 12 Baker Road
"""

SCREENSHOT = """Shopping List
- milk
- bread
- call mom tomorrow
note to self: buy new shoes this weekend
"""


def text_pdf(lines):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    y = 72
    for line in lines.split("\n"):
        page.insert_text((72, y), line, fontsize=12)
        y += 24
    data = doc.tobytes()
    doc.close()
    return data


def upload(client, data, name, category=""):
    return client.post("/reports/upload", data={"file": (io.BytesIO(data), name), "category": category},
                       content_type="multipart/form-data", headers={"X-Requested-With": "XMLHttpRequest"})


# ---- validation: what must be rejected --------------------------------------

@pytest.mark.parametrize("text", [RESUME, IDCARD, SCREENSHOT])
def test_non_medical_documents_rejected(text):
    ok, reason = clf.is_medical_document(text)
    assert not ok and reason


def test_resume_with_medical_words_still_rejected():
    # mentions cardiology + hospital, but is a resume -> must not pass
    ok, reason = clf.is_medical_document(RESUME)
    assert not ok


@pytest.mark.parametrize("text,category", [
    (BLOOD, "Blood Test"), (URINE, "Urine Test"), (XRAY, "Radiology"),
    (USG, "Imaging"), (RX, "Prescription"), (DISCHARGE, "Discharge Summary"),
])
def test_medical_documents_pass_validation(text, category):
    ok, reason = clf.is_medical_document(text)
    assert ok, reason


# ---- classification -----------------------------------------------------------

@pytest.mark.parametrize("text,category", [
    (BLOOD, "Blood Test"), (URINE, "Urine Test"), (XRAY, "Radiology"),
    (USG, "Imaging"), (RX, "Prescription"), (DISCHARGE, "Discharge Summary"),
])
def test_classification_of_each_category(text, category):
    result = clf.classify_document(text)
    assert result["category"] == category, result
    assert result["confidence"] > 0


def test_short_or_empty_text_not_medical():
    assert not clf.is_medical_document("hello world")[0]
    assert not clf.is_medical_document("")[0]


# ---- patient name extraction ---------------------------------------------------

def test_patient_name_from_labelled_lines():
    assert ocr.extract_patient_name("Patient: Test Person\nHemoglobin 11.2") == ("Test Person", False)
    assert ocr.extract_patient_name("Patient Name: Ramesh Kumar\nAge: 40") == ("Ramesh Kumar", False)
    assert ocr.extract_patient_name("Name: Aisha Shaikh") == ("Aisha Shaikh", False)


def test_patient_name_not_invented():
    name, needs_review = ocr.extract_patient_name("Hemoglobin 11.2 g/dL 13.0 - 17.0")
    assert name is None and needs_review is True


# ---- full pipeline: upload, auto-classify, extract, store ---------------------

@pytest.mark.parametrize("text,category,name", [
    (BLOOD, "Blood Test", "Test Person"),
    (URINE, "Urine Test", "Test Person"),
    (XRAY, "Radiology", "Test Person"),
    (USG, "Imaging", "Test Person"),
    (RX, "Prescription", "Test Person"),
    (DISCHARGE, "Discharge Summary", "Test Person"),
])
def test_upload_auto_classifies_and_reads_patient(pclient, text, category, name):
    r = upload(pclient, text_pdf(text), "doc.pdf")
    assert r.status_code == 200 and r.get_json()["ok"], r.get_json()
    rep = MedicalReport.query.one()
    assert rep.ocr_status == "completed"
    assert rep.category == category
    assert rep.category_confidence is not None and rep.category_confidence > 0
    assert rep.patient_name == name and not rep.name_needs_review


def test_blood_test_values_extracted_with_flags(pclient):
    r = upload(pclient, text_pdf(BLOOD), "cbc.pdf")
    assert r.get_json()["ok"]
    rep = MedicalReport.query.one()
    row = {x.test_name: x for x in rep.results}["Hemoglobin"]
    assert row.value == "11.2" and row.flag == "low"
    page = pclient.get(f"/reports/{rep.id}").data
    assert b"LOW" in page and b"Blood Test" in page


def test_prescription_medicines_extracted(pclient):
    upload(pclient, text_pdf(RX), "rx.pdf")
    rep = MedicalReport.query.one()
    assert rep.category == "Prescription"
    meds = (rep.structured_data or {}).get("medication_lines", [])
    assert any("Azithromycin" in m for m in meds)
    fields = (rep.structured_data or {}).get("fields", {})
    assert fields.get("doctor") == "Dr. Sample Kumar"


def test_discharge_summary_fields_extracted(pclient):
    upload(pclient, text_pdf(DISCHARGE), "discharge.pdf")
    rep = MedicalReport.query.one()
    assert rep.category == "Discharge Summary"
    fields = (rep.structured_data or {}).get("fields", {})
    assert "gastroenteritis" in fields.get("diagnosis", "").lower()
    assert fields.get("admission_date") == "01-03-2025"
    assert fields.get("discharge_date") == "05-03-2025"


@pytest.mark.parametrize("text", [RESUME, IDCARD])
def test_upload_rejects_non_medical_document(pclient, text):
    r = upload(pclient, text_pdf(text), "resume.pdf")
    assert r.status_code == 422
    assert "does not appear to be a valid medical document" in r.get_json()["error"]
    assert MedicalReport.query.count() == 0      # nothing was saved


def test_rejection_also_applies_when_user_picks_category(pclient):
    # A resume must be rejected even if the user forces a category
    r = upload(pclient, text_pdf(RESUME), "resume.pdf", category="Blood Test")
    assert r.status_code == 422
    assert MedicalReport.query.count() == 0


def test_category_filter_shows_only_its_reports(pclient):
    upload(pclient, text_pdf(BLOOD), "blood.pdf")
    upload(pclient, text_pdf(XRAY), "xray.pdf")
    blood_page = pclient.get("/reports/?category=Blood+Test").data
    assert b"blood.pdf" in blood_page and b"xray.pdf" not in blood_page
    xray_page = pclient.get("/reports/?category=Radiology").data
    assert b"xray.pdf" in xray_page and b"blood.pdf" not in xray_page
    all_page = pclient.get("/reports/").data
    assert b"blood.pdf" in all_page and b"xray.pdf" in all_page
