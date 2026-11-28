from app.extensions import db


def test_profile_add_edit_save(pclient, patient):
    data = {"full_name": "Pat Updated", "phone": "+91 91111 22222", "date_of_birth": "1990-05-06", "gender": "Female", "address": "12 Test Road",
            "blood_group": "B+", "conditions": "Asthma", "allergies": "Penicillin", "current_medications": "Inhaler", "medical_history": "Appendectomy 2015",
            "ec_name": "Mom", "ec_phone": "+91 92222 33333", "ec_relationship": "Mother"}
    r = pclient.post("/profile", data=data)
    assert r.status_code == 302
    db.session.refresh(patient)
    assert patient.full_name == "Pat Updated" and patient.medical_background.blood_group == "B+"
    assert patient.emergency_contact.phone == "+91 92222 33333" and patient.profile.gender == "Female"
    page = pclient.get("/profile").data
    assert b"Penicillin" in page and b"Mother" in page
    # edit again
    pclient.post("/profile", data=dict(data, allergies="None known", ec_phone="+91 93333 44444"))
    db.session.refresh(patient)
    assert patient.medical_background.allergies == "None known" and patient.emergency_contact.phone == "+91 93333 44444"
    assert patient.profile_completion() == 100


def test_profile_validation(pclient):
    r = pclient.post("/profile", data={"full_name": "A", "phone": "x", "date_of_birth": "", "blood_group": "Z+"})
    assert r.status_code == 400 and b"Please correct" in r.data or b"is-invalid" in r.data
