import io
import os

from app.extensions import db
from app.models import MedicalReport
from app.services import ocr_service as ocr
from .conftest import login


def upload(client, data, name, category="Blood Test"):
    return client.post("/reports/upload", data={"file": (io.BytesIO(data), name), "category": category},
                       content_type="multipart/form-data", headers={"X-Requested-With": "XMLHttpRequest"})


def values(report):
    return {r.test_name: r for r in report.results}


def check_lab_values(report):
    v = values(report)
    assert "Hemoglobin" in v, report.extracted_text
    hb = v["Hemoglobin"]
    assert hb.value == "11.2" and hb.unit.lower() == "g/dl" and hb.reference_range.replace(" ", "") == "13.0-17.0" and hb.flag == "low"
    assert v["Fasting Blood Sugar"].flag == "high"


def test_digital_pdf_text_extraction(pclient, digital_pdf):
    r = upload(pclient, digital_pdf, "cbc.pdf")
    assert r.status_code == 200 and r.get_json()["ok"]
    rep = MedicalReport.query.one()
    assert rep.ocr_status == "completed" and rep.ocr_method == "digital_text" and rep.mean_confidence is None
    assert "CITY DIAGNOSTICS" in rep.extracted_text
    check_lab_values(rep)
    # stored privately under a random server-side name
    path = ocr.report_path(rep)
    assert os.path.isfile(path) and "cbc" not in rep.stored_filename and rep.original_filename == "cbc.pdf"


def test_scanned_pdf_uses_ocr(pclient, scanned_pdf):
    upload(pclient, scanned_pdf, "scan.pdf")
    rep = MedicalReport.query.one()
    assert rep.ocr_status == "completed" and rep.ocr_method == "ocr" and rep.mean_confidence and rep.mean_confidence > 50
    assert "Hemoglobin" in rep.extracted_text
    check_lab_values(rep)


def test_png_upload_ocr(pclient, lab_png):
    upload(pclient, lab_png, "report.png")
    rep = MedicalReport.query.one()
    assert rep.ocr_status == "completed" and rep.mime_type == "image/png"
    check_lab_values(rep)


def test_jpg_upload_ocr(pclient, lab_jpg):
    for name in ("report.jpg", "report2.JPEG"):
        upload(pclient, lab_jpg, name)
    reps = MedicalReport.query.all()
    assert len(reps) == 2 and all(r.ocr_status == "completed" and r.mime_type == "image/jpeg" for r in reps)
    check_lab_values(reps[0])


def test_invalid_uploads_rejected(pclient, lab_png):
    assert upload(pclient, b"MZ not a real file", "virus.exe").status_code == 400
    r = upload(pclient, b"just text pretending", "fake.pdf")
    assert r.status_code == 400 and "does not match" in r.get_json()["error"]
    assert upload(pclient, lab_png, "image.pdf").status_code == 400      # PNG bytes with .pdf name
    assert upload(pclient, b"%PDF-1.4 garbage garbage", "broken.pdf").status_code == 400
    assert upload(pclient, b"", "empty.png").status_code == 400
    assert upload(pclient, b"\x89PNG\r\n\x1a\n" + b"0" * 50, "corrupt.png").status_code == 400
    assert MedicalReport.query.count() == 0


def test_large_file_rejected(app, pclient):
    app.config["MAX_UPLOAD_MB"] = 1
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
    big = b"%PDF-1.4\n" + b"0" * (1536 * 1024)
    r = upload(pclient, big, "big.pdf")
    assert r.status_code == 400 and "too large" in r.get_json()["error"]
    r = upload(pclient, b"%PDF-1.4\n" + b"0" * (3 * 1024 * 1024), "huge.pdf")  # beyond request cap
    assert r.status_code == 413
    assert MedicalReport.query.count() == 0


def test_blank_scan_is_refused_with_a_clear_message(pclient):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buf, "PNG")  # blank page
    r = upload(pclient, buf.getvalue(), "blank.png")
    assert r.status_code == 422 and "No readable text" in r.get_json()["error"]
    assert MedicalReport.query.count() == 0          # nothing is stored for an unreadable file


def test_tesseract_missing_handled(app, pclient, lab_png, monkeypatch):
    def boom():
        raise RuntimeError("no tesseract")
    monkeypatch.setattr(ocr.pytesseract, "get_tesseract_version", boom)
    r = upload(pclient, lab_png, "x.png")
    assert r.status_code == 503 and "Tesseract" in r.get_json()["error"] and "Nothing was saved" in r.get_json()["error"]
    assert MedicalReport.query.count() == 0


def test_digital_pdf_works_without_tesseract(app, pclient, digital_pdf, monkeypatch):
    def boom():
        raise RuntimeError("no tesseract")
    monkeypatch.setattr(ocr.pytesseract, "get_tesseract_version", boom)
    assert upload(pclient, digital_pdf, "cbc.pdf").get_json()["ok"]   # text layer needs no OCR engine


def test_review_and_correct_text_and_values(pclient, lab_png):
    upload(pclient, lab_png, "r.png")
    rep = MedicalReport.query.one()
    row = values(rep)["Hemoglobin"]
    # correct a value; verified -> flag recomputed
    pclient.post(f"/reports/{rep.id}/results/{row.id}", data={"test_name": "Hemoglobin", "value": "14.0", "unit": "g/dL",
                                                           "reference_range": "13.0 - 17.0", "is_verified": "1"})
    db.session.refresh(row)
    assert row.value == "14.0" and row.flag == "normal" and row.is_verified and row.user_corrected
    # edit text & mark verified
    pclient.post(f"/reports/{rep.id}/text", data={"text": "Corrected text\nHemoglobin 9.0 g/dL 13.0 - 17.0", "verified": "1", "reparse": "1"})
    db.session.refresh(rep)
    assert rep.corrected_text.startswith("Corrected") and rep.is_verified and rep.extracted_text.startswith("CITY") or "CITY" in rep.extracted_text
    assert values(rep)["Hemoglobin"].value == "9.0"
    assert b"Corrected text" in pclient.get(f"/reports/{rep.id}").data


def test_flag_requires_range_and_confidence():
    assert ocr.compute_flag("11.2", "g/dL", "13.0 - 17.0") == "low"
    assert ocr.compute_flag("11.2", None, "13.0 - 17.0") == "low"         # range printed on the row is enough
    assert ocr.compute_flag("11.2", "g/dL", None) is None                 # no range
    assert ocr.compute_flag("11.2", "g/dL", "13.0 - 17.0", trusted=False) is None  # low confidence
    assert ocr.compute_flag("abc", "g/dL", "13.0 - 17.0") is None
    assert ocr.compute_flag("210", "mg/dL", "< 200") == "high"
    items = ocr.parse_lab_values([("Hemoglobin 11.2 g/dL 13.0 - 17.0", 35.0)], 60)
    assert items[0]["low_confidence"] is True and items[0]["flag"] is None
    assert "low OCR confidence" in items[0]["review_reason"]
    no_range = ocr.parse_lab_values([("Vitamin B12 250 pg/mL", None)], 60)[0]
    assert no_range["flag"] is None and "no reference range" in no_range["review_reason"]


def test_non_lab_lines_not_parsed():
    for line in ["Age : 34 Years", "Date 12-03-2025", "Patient ID 12345", "Flat 12 Baker Road", "Collected on 12/03/2025 10:30"]:
        assert ocr.parse_lab_line(line) is None, line


def test_report_file_privacy(app, pclient, patient2, lab_png):
    upload(pclient, lab_png, "mine.png")
    rep = MedicalReport.query.one()
    assert pclient.get(f"/reports/{rep.id}/file").status_code == 200
    # other user, anonymous, direct static guess
    c2 = app.test_client(); login(c2, patient2.email)
    assert c2.get(f"/reports/{rep.id}/file").status_code == 404
    assert c2.get(f"/reports/{rep.id}").status_code == 404
    assert c2.post(f"/reports/{rep.id}/delete").status_code == 404
    assert c2.post(f"/reports/{rep.id}/text", data={"text": "x"}).status_code == 404
    anon = app.test_client()
    assert anon.get(f"/reports/{rep.id}/file").status_code == 302
    assert anon.get(f"/static/../private_uploads/{patient2.id}/{rep.stored_filename}").status_code == 404
    assert b"<script" not in pclient.get(f"/reports/{rep.id}/file").data[:100]


def test_delete_removes_file_and_rows(pclient, lab_png):
    upload(pclient, lab_png, "d.png")
    rep = MedicalReport.query.one()
    path = ocr.report_path(rep)
    pclient.post(f"/reports/{rep.id}/delete")
    assert MedicalReport.query.count() == 0 and not os.path.exists(path)
