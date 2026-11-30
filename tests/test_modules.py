from datetime import timedelta

from app.extensions import db
from app.models import (EmergencyRequest, HealthMeasurement, Medication, MedicationActivity, Notification)
from app.utils.timeutil import local_now, local_today
from .conftest import login, make_user

MED = {"name": "Sample Vitamin", "dosage": "1 tablet", "frequency": "Once daily", "reminder_time": "08:00",
       "start_date": "2025-01-01", "end_date": "", "notes": "with water"}


# ----------------------------------------------------------------- medication
def test_medication_crud_and_logging(pclient, patient):
    assert pclient.post("/medications/add", data=MED).status_code == 302
    m = Medication.query.one()
    assert m.user_id == patient.id and m.dosage == "1 tablet"
    assert b"Sample Vitamin" in pclient.get("/medications/").data
    pclient.post(f"/medications/{m.id}/edit", data=dict(MED, name="Renamed", dosage="2 tablets"))
    db.session.refresh(m); assert m.name == "Renamed" and m.dosage == "2 tablets"
    pclient.post(f"/medications/{m.id}/log", data={"status": "taken"})
    pclient.post(f"/medications/{m.id}/log", data={"status": "missed"})
    assert sorted(a.status for a in MedicationActivity.query.all()) == ["missed", "taken"]
    page = pclient.get("/medications/").data
    assert b"Medication history" in page and b"Taken" in page.title() or b"taken" in page
    pclient.post(f"/medications/{m.id}/log", data={"status": "bogus"})
    assert MedicationActivity.query.count() == 2
    pclient.post(f"/medications/{m.id}/delete")
    assert Medication.query.count() == 0 and MedicationActivity.query.count() == 0


def test_medication_validation_and_completed(pclient):
    pclient.post("/medications/add", data=dict(MED, name=""))
    pclient.post("/medications/add", data=dict(MED, dosage=""))
    pclient.post("/medications/add", data=dict(MED, end_date="2024-01-01"))          # end before start
    pclient.post("/medications/add", data=dict(MED, frequency="Hourly"))
    assert Medication.query.count() == 0
    pclient.post("/medications/add", data=dict(MED, start_date="2024-01-01", end_date="2024-02-01"))
    page = pclient.get("/medications/").data
    assert b"Completed schedules (1)" in page and b"Active medications (0)" in page


def test_medication_due_api(pclient):
    today = local_today().isoformat()
    pclient.post("/medications/add", data=dict(MED, reminder_time="00:00", start_date=today))
    pclient.post("/medications/add", data=dict(MED, name="Later", reminder_time="23:59", start_date=today))
    due = pclient.get("/medications/api/due").get_json()
    names = [d["name"] for d in due["due"]]
    assert "Sample Vitamin" in names and "Later" not in names or local_now().hour == 23
    med = Medication.query.filter_by(name="Sample Vitamin").one()
    pclient.post(f"/medications/{med.id}/log", data={"status": "taken"})
    assert "Sample Vitamin" not in [d["name"] for d in pclient.get("/medications/api/due").get_json()["due"]]


def test_medication_isolation(app, pclient, patient2):
    pclient.post("/medications/add", data=MED)
    m = Medication.query.one()
    c2 = app.test_client(); login(c2, patient2.email)
    assert c2.post(f"/medications/{m.id}/delete").status_code == 404
    assert c2.post(f"/medications/{m.id}/edit", data=MED).status_code == 404
    assert c2.post(f"/medications/{m.id}/log", data={"status": "taken"}).status_code == 404
    assert b"Sample Vitamin" not in c2.get("/medications/").data


# ----------------------------------------------------------------- health tracker
M = {"measured_at": "2025-03-01T08:30", "systolic": "120", "diastolic": "80", "glucose": "95.5", "weight": "70.2", "heart_rate": "72", "notes": "morning"}


def test_measurements_add_edit_delete_and_chart_data(pclient, patient):
    pclient.post("/health/add", data=M)
    pclient.post("/health/add", data=dict(M, measured_at="2025-03-05T09:00", systolic="130", diastolic="85", weight="69.8"))
    assert HealthMeasurement.query.count() == 2
    data = pclient.get("/health/api/data").get_json()
    assert data["count"] == 2 and data["points"][0]["systolic"] == 120 and data["points"][1]["weight"] == 69.8
    m = HealthMeasurement.query.order_by(HealthMeasurement.measured_at).first()
    pclient.post(f"/health/{m.id}/edit", data=dict(M, systolic="118"))
    db.session.refresh(m); assert m.systolic == 118
    # date filtering
    only = pclient.get("/health/api/data?from=2025-03-04&to=2025-03-06").get_json()
    assert only["count"] == 1 and only["points"][0]["systolic"] == 130
    assert pclient.get("/health/api/data?from=2030-01-01").get_json()["count"] == 0
    pclient.post(f"/health/{m.id}/delete")
    assert HealthMeasurement.query.count() == 1


def test_measurement_validation(pclient):
    for bad in [dict(M, systolic="500"), dict(M, systolic="80", diastolic="120"), dict(M, glucose="abc"), dict(M, diastolic=""),
                dict(M, measured_at="2999-01-01T00:00"), dict(M, measured_at="nonsense"),
                {"measured_at": "2025-03-01T08:30"}]:
        pclient.post("/health/add", data=bad)
    assert HealthMeasurement.query.count() == 0
    pclient.post("/health/add", data={"measured_at": "2025-03-01T08:30", "weight": "70"})   # single value is fine
    assert HealthMeasurement.query.count() == 1


def test_chart_data_isolated_per_user(app, pclient, patient2):
    pclient.post("/health/add", data=M)
    c2 = app.test_client(); login(c2, patient2.email)
    assert c2.get("/health/api/data").get_json()["count"] == 0
    m = HealthMeasurement.query.one()
    assert c2.post(f"/health/{m.id}/delete").status_code == 404
    assert c2.post(f"/health/{m.id}/edit", data=M).status_code == 404


def test_empty_tracker_has_no_fake_data(pclient):
    d = pclient.get("/health/api/data").get_json()
    assert d["count"] == 0 and d["points"] == []


# ----------------------------------------------------------------- history & dashboard
def test_history_shows_only_own_records_and_filters(app, pclient, patient, patient2):
    pclient.post("/health/add", data=M)
    pclient.post("/medications/add", data=MED)
    pclient.post("/symptoms/assess", data={"description": "fever and cough", "onset": "Today", "severity": "Mild", "progression": "Getting better", "experienced_before": "No"})
    c2 = app.test_client(); login(c2, patient2.email)
    c2.post("/health/add", data=dict(M, notes="SECRET-OTHER", weight="99"))
    page = pclient.get("/history/").data
    SYM, HM = "Symptom assessment \u2013".encode(), b'fw-semibold">Health measurement<'
    # the other patient's reading ("Weight 99 kg") must not appear - checked as text, not a bare "99",
    # which can legitimately occur inside cache-busting asset hashes
    assert SYM in page and HM in page and b"Weight 99 kg" not in page and b"SECRET-OTHER" not in page
    only = pclient.get("/history/?type=measurement").data
    assert HM in only and SYM not in only
    assert b"Weight 70.2" in pclient.get("/history/?q=70.2").data
    none = pclient.get("/history/?q=zzz").data
    assert HM not in none and SYM not in none and b"No records match" in none
    assert SYM in pclient.get("/history/?sort=asc&from=2020-01-01").data
    assert SYM not in pclient.get("/history/?from=2999-01-01").data


def test_dashboard_uses_user_data(app, pclient, patient2):
    pclient.post("/health/add", data=M)
    page = pclient.get("/dashboard").data
    assert b", Pat</h1>" in page and b"120/80" in page
    assert b"What do you want to do?" in page and b"Get set up" in page and b'id="nextTitle"' in page
    c2 = app.test_client(); login(c2, patient2.email)
    assert b"120/80" not in c2.get("/dashboard").data


# ----------------------------------------------------------------- emergency
def test_sos_with_gps_location_and_admin_visibility(app, pclient, patient, admin):
    patient.medical_background.blood_group = "O+"; patient.medical_background.allergies = "Peanuts"
    patient.emergency_contact.name = "Mum"; patient.emergency_contact.phone = "+91 90000 11111"
    db.session.commit()
    assert pclient.post("/emergency/request", json={"latitude": 12.97, "longitude": 77.59, "accuracy": 20}).status_code == 400   # no confirmation
    assert EmergencyRequest.query.count() == 0
    r = pclient.post("/emergency/request", json={"confirm": True, "latitude": 12.9716, "longitude": 77.5946, "accuracy": 18.4, "message": "help"})
    assert r.status_code == 200 and r.get_json()["ok"]
    e = EmergencyRequest.query.one()
    assert e.status == "open" and e.location_source == "gps" and float(e.latitude) == 12.9716 and e.created_at
    assert e.info_snapshot["blood_group"] == "O+" and e.info_snapshot["emergency_contact"]["name"] == "Mum"
    detail = pclient.get(f"/emergency/{e.id}").data
    # no hospital accounts with locations exist here, so the request goes to every hospital
    assert b"does not dispatch ambulances" in detail and b"Sent to all hospitals" in detail and b"112" in detail
    assert Notification.query.filter_by(user_id=admin.id, category="emergency").count() == 1
    ac = app.test_client(); login(ac, admin.email)
    page = ac.get("/admin/emergencies").data
    assert b"Pat Ient" in page and b"Peanuts" in page and b"12.97160" in page
    # admin status updates
    for status in ("acknowledged", "in_progress", "resolved"):
        ac.post(f"/admin/emergencies/{e.id}", data={"status": status, "admin_note": "called user"})
        db.session.refresh(e); assert e.status == status
    assert e.admin_note == "called user" and e.handled_by_id == admin.id
    assert ac.post(f"/admin/emergencies/{e.id}", data={"status": "bogus"}).status_code == 400
    assert Notification.query.filter_by(user_id=patient.id, category="emergency").count() == 3


def test_sos_manual_location_and_none(pclient):
    pclient.post("/emergency/request", json={"confirm": True, "manual_location": "Near City Hospital, Pune"})
    pclient.post("/emergency/request", json={"confirm": True})
    a, b = EmergencyRequest.query.order_by(EmergencyRequest.id).all()
    assert a.location_source == "manual" and a.location_text == "Near City Hospital, Pune" and a.latitude is None
    assert b.location_source == "none" and b.location_text == "Not provided"
    assert pclient.post("/emergency/request", json={"confirm": True, "latitude": 999, "longitude": 10}).status_code == 400


def test_sos_privacy_setting_hides_medical_details(pclient, patient):
    patient.medical_background.blood_group = "A+"; db.session.commit()
    pclient.post("/settings/preferences", data={"section": "privacy"})          # both switches off
    pclient.post("/emergency/request", json={"confirm": True})
    e = EmergencyRequest.query.one()
    assert e.info_snapshot["medical_shared"] is False and "blood_group" not in e.info_snapshot


def test_emergency_isolation_and_admin_only(app, pclient, patient2, admin):
    pclient.post("/emergency/request", json={"confirm": True})
    e = EmergencyRequest.query.one()
    c2 = app.test_client(); login(c2, patient2.email)
    assert c2.get(f"/emergency/{e.id}").status_code == 404
    assert c2.post(f"/emergency/{e.id}/cancel").status_code == 404
    assert c2.get("/admin/emergencies").status_code == 403
    assert c2.post(f"/admin/emergencies/{e.id}", data={"status": "resolved"}).status_code == 403
    pclient.post(f"/emergency/{e.id}/cancel"); db.session.refresh(e); assert e.status == "cancelled"


# ----------------------------------------------------------------- admin
def test_admin_dashboard_and_management(app, admin, patient, doctor):
    ac = app.test_client(); login(ac, admin.email)
    page = ac.get("/admin/").data
    assert b"Total users" in page and b"Total emergency requests" in page
    from app.models import Specialization, User, Doctor
    ac.post("/admin/specializations", data={"name": "Cardiology", "description": "heart"})
    assert Specialization.query.filter_by(name="Cardiology").count() == 1
    ac.post("/admin/specializations", data={"name": "Cardiology"})                 # duplicate rejected
    assert Specialization.query.filter_by(name="Cardiology").count() == 1
    spec = Specialization.query.filter_by(name="Cardiology").one()
    r = ac.post("/admin/doctors/new", data={"full_name": "Dr. Added", "email": "added@example.com", "phone": "+91 98000 00000", "password": "Doc!Pass123",
                                            "specialization_id": spec.id, "experience_years": "8", "consultation_fee": "800", "qualifications": "MBBS", "is_listed": "1"})
    assert r.status_code == 302
    new = User.query.filter_by(email="added@example.com").one()
    assert new.role == "doctor" and new.doctor.consultation_fee == 800
    assert ac.post("/admin/doctors/new", data={"full_name": "x"}).status_code == 400
    ac.post(f"/admin/users/{patient.id}/toggle"); db.session.refresh(patient); assert not patient.is_active
    ac.post(f"/admin/users/{admin.id}/toggle"); db.session.refresh(admin); assert admin.is_active   # cannot lock yourself out
    assert b"Dr. Added" in ac.get("/admin/doctors").data and b"pat@example.com" in ac.get("/admin/users").data
    assert b"admin.user_deactivate" in ac.get("/admin/activity").data
    ac.post(f"/admin/specializations", data={"_action": "delete", "id": doctor.specialization_id})
    assert db.session.get(Specialization, doctor.specialization_id) is not None          # in use -> refused


# ----------------------------------------------------------------- settings / privacy / security headers
def test_settings_preferences_export_and_delete(app, pclient, patient):
    pclient.post("/settings/preferences", data={"section": "notifications", "notify_appointments": "1"})
    db.session.refresh(patient.profile); assert patient.profile.notify_medication is False and patient.profile.notify_appointments is True
    assert pclient.get("/medications/api/due").get_json()["enabled"] is False
    pclient.post("/health/add", data=M)
    exp = pclient.get("/settings/export")
    assert exp.status_code == 200 and b"health_measurements" in exp.data and b"pat@example.com" in exp.data
    pclient.post("/settings/delete-account", data={"password": "wrong"})
    from app.models import User
    assert User.query.filter_by(email="pat@example.com").count() == 1
    pclient.post("/settings/delete-account", data={"password": "Str0ng!Pass"})
    assert User.query.filter_by(email="pat@example.com").count() == 0 and HealthMeasurement.query.count() == 0


def test_security_headers_and_error_pages(client, pclient):
    r = client.get("/")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert client.get("/does-not-exist").status_code == 404
    assert "no-store" in pclient.get("/dashboard").headers["Cache-Control"]
    assert pclient.get("/health/api/data").status_code == 200
    anon = client.get("/health/api/data", headers={"X-Requested-With": "XMLHttpRequest"})
    assert anon.status_code == 401 and anon.get_json()["ok"] is False


def test_landing_page_is_honest_and_complete(client, doctor):
    page = client.get("/").data
    for text in (b"Create a free account", b"Log in", b"What HealthBridge is not", b"Call 112",
                 b"Example screens. No real patient data.", b"Terms of Service", b"Privacy Policy", b"Cookie Policy"):
        assert text in page, text
    for anchor in (b'id="what"', b'id="reports"', b'id="emergency"', b'id="faq"'):
        assert anchor in page
    # no invented social proof or vanity numbers
    for bad in (b"testimonial", b"doctors listed", b"happy patients", b"trusted by"):
        assert bad not in page.lower()


def test_rate_limit_on_login(tmp_path):
    """Build a separate app with rate limiting switched on."""
    from app import create_app
    from config import TestingConfig
    TestingConfig.RATELIMIT_ENABLED = True
    TestingConfig.UPLOAD_FOLDER = str(tmp_path)
    try:
        app = create_app("testing")
    finally:
        TestingConfig.RATELIMIT_ENABLED = False
    with app.app_context():
        db.drop_all(); db.create_all()
        make_user("rl@example.com")
        c = app.test_client()
        codes = [c.post("/login", data={"email": "rl@example.com", "password": "bad"}).status_code for _ in range(14)]
        assert codes[0] == 401 and 429 in codes
        db.session.remove(); db.drop_all()
