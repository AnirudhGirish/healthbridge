from app.extensions import db
from app.models import EmergencyRequest, HospitalProfile, Notification, User
from .conftest import PW, login, make_user


def make_hospital():
    user = make_user("hospital@example.com", "hospital", "Hospital Contact")
    user.hospital_profile = HospitalProfile(hospital_name="Test City Hospital", address="1 Test Road")
    db.session.commit()
    return user


def test_hospital_account_created_by_admin(client, admin):
    login(client, admin.email)
    response = client.post("/admin/hospitals/new", data={
        "hospital_name": "Test City Hospital",
        "contact_name": "Hospital Contact",
        "email": "hospital@example.com",
        "phone": "+91 98765 43210",
        "address": "1 Test Road, Test City",
        "password": PW,
    }, follow_redirects=True)
    assert response.status_code == 200
    hospital = User.query.filter_by(email="hospital@example.com").one()
    assert hospital.role == "hospital"
    assert hospital.hospital_profile.hospital_name == "Test City Hospital"


def test_hospital_can_accept_sos_and_update_status(client, patient):
    hospital = make_hospital()
    req = EmergencyRequest(user_id=patient.id, manual_location="Test Road", location_source="manual",
                           status="open", info_snapshot={"name": patient.full_name, "medical_shared": False})
    db.session.add(req)
    db.session.commit()

    login(client, hospital.email)
    dashboard = client.get("/hospital/")
    assert dashboard.status_code == 200
    accepted = client.post(f"/hospital/emergencies/{req.id}/accept", follow_redirects=True)
    assert accepted.status_code == 200
    db.session.refresh(req)
    assert req.assigned_hospital_id == hospital.id
    assert req.status == "acknowledged"
    assert Notification.query.filter_by(user_id=patient.id, category="emergency").count() == 1

    updated = client.post(f"/hospital/emergencies/{req.id}/update",
                          data={"status": "in_progress", "hospital_note": "Team notified"}, follow_redirects=True)
    assert updated.status_code == 200
    db.session.refresh(req)
    assert req.status == "in_progress"
    assert req.hospital_note == "Team notified"


def test_non_hospital_cannot_open_hospital_dashboard(client, patient):
    login(client, patient.email)
    assert client.get("/hospital/").status_code == 403


def test_hospital_without_profile_does_not_crash(client, patient):
    user = make_user("hospital2@example.com", "hospital", "No Profile Hospital")
    req = EmergencyRequest(user_id=patient.id, manual_location="Test Road", location_source="manual",
                           status="open", info_snapshot={"name": patient.full_name, "medical_shared": False})
    db.session.add(req)
    db.session.commit()

    login(client, user.email)
    updated = client.post(f"/hospital/emergencies/{req.id}/accept", follow_redirects=True)
    assert updated.status_code == 200
    db.session.refresh(req)
    assert req.assigned_hospital_id == user.id
