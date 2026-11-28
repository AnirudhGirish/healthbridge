import pytest

from app.models import SymptomAssessment
from app.services import symptom_service as svc

BASE = {"onset": "A few days ago", "severity": "Mild", "progression": "Staying the same", "experienced_before": "No"}


def run(text, **kw):
    return svc.assess(text, **{**{"severity": "Mild", "progression": "Staying the same", "onset": "Today"}, **kw})


def test_single_symptom():
    r = run("I have a headache")
    assert [s["id"] for s in r["recognized_symptoms"]] == ["headache"] and r["risk_level"] == "Low"


def test_multiple_free_text_symptoms_with_duration():
    r = run("I have been experiencing fever, headache, and body pain for two days.", onset="A few days ago")
    ids = {s["id"] for s in r["recognized_symptoms"]}
    assert {"fever", "headache", "body_ache"} <= ids and r["duration_days"] == 2
    names = [c["condition_name"] for c in r["conditions"]]
    assert any("flu" in n.lower() for n in names)
    assert all("%" not in str(c) for c in r["conditions"])  # no fabricated probabilities


def test_misspellings_are_understood():
    ids = {s["id"] for s in run("headach and feaver with sore throte")["recognized_symptoms"]}
    assert {"headache", "fever", "sore_throat"} <= ids


def test_negation_is_respected():
    r = run("No fever but a bad cough and runny nose")
    ids = {s["id"] for s in r["recognized_symptoms"]}
    assert "fever" not in ids and "cough" in ids and "fever" in {s["id"] for s in r["negated_symptoms"]}
    r = run("I don't have chest pain or shortness of breath, just a mild headache")
    assert r["risk_level"] == "Low" and not r["red_flags"]


@pytest.mark.parametrize("text", ["crushing chest pain and sweating", "I can't breathe", "my face is drooping and my speech is slurred",
                                  "I am coughing up blood", "I want to die", "I fainted and passed out", "vomiting blood since morning",
                                  "I have had a seizure"])
def test_emergency_red_flags_are_urgent_even_if_user_says_mild(text):
    r = run(text, severity="Mild")
    assert r["risk_level"] == "Urgent" and r["red_flags"], text
    assert any("112" in rec or "14416" in rec or "emergency" in rec.lower() for rec in r["recommendations"])


def test_fever_with_stiff_neck_urgent():
    assert run("fever and a stiff neck")["risk_level"] == "Urgent"


def test_unknown_symptoms_give_uncertainty_not_a_diagnosis():
    r = run("my elbow makes a clicking noise")
    assert r["is_uncertain"] and r["conditions"] == [] and r["risk_level"] != "Low"
    assert "healthcare professional" in " ".join(r["recommendations"]).lower()


def test_severity_progression_background_raise_risk():
    assert run("cough", severity="Severe")["risk_level"] == "High"
    assert run("cough", severity="Moderate")["risk_level"] == "Moderate"
    assert run("cough", progression="Getting worse")["risk_level"] == "Moderate"
    assert run("cough", conditions="type 2 diabetes")["risk_level"] == "Moderate"
    assert run("fever for 9 days")["risk_level"] in ("High", "Urgent")


def test_no_medication_advice_in_output():
    r = run("fever and headache")
    text = " ".join(r["recommendations"] + r["risk_reasons"]).lower()
    for drug in ("paracetamol", "ibuprofen", "aspirin", "mg ", "tablet", "antibiotic"):
        assert drug not in text


def test_assessment_endpoint_saves_to_db_and_history(pclient, patient):
    data = dict(BASE, description="fever, headache and body pain for two days", conditions="", medications="", allergies="", history="")
    r = pclient.post("/symptoms/assess", data=data)
    assert r.status_code == 302
    a = SymptomAssessment.query.one()
    assert a.user_id == patient.id and a.risk_level and a.results and a.created_at
    page = pclient.get(r.headers["Location"]).data
    assert b"Possible conditions" in page and b"Urgency" in page and b"not a diagnosis" in page.lower()
    assert b"Why it is listed" in page and b"Recommended next steps" in page and b"Follow-up questions" in page
    assert b"fever" in pclient.get("/symptoms/history").data.lower()


def test_assessment_json_endpoint(pclient):
    r = pclient.post("/symptoms/assess", json=dict(BASE, description="stomach pain and vomiting"))
    assert r.status_code == 200 and r.get_json()["ok"] and "redirect" in r.get_json()


def test_assessment_validation(pclient):
    assert pclient.post("/symptoms/assess", data=dict(BASE, description="")).status_code == 400
    assert pclient.post("/symptoms/assess", data=dict(BASE, description="12345 !!!")).status_code == 400
    r = pclient.post("/symptoms/assess", json={"description": "cough"})
    assert r.status_code == 400 and "severity" in r.get_json()["errors"]
    assert SymptomAssessment.query.count() == 0


def test_cannot_view_other_users_assessment(app, pclient, patient2):
    from .conftest import login
    pclient.post("/symptoms/assess", data=dict(BASE, description="cough"))
    aid = SymptomAssessment.query.one().id
    c2 = app.test_client()
    login(c2, patient2.email)
    assert c2.get(f"/symptoms/{aid}").status_code == 404
    assert c2.post(f"/symptoms/{aid}/delete").status_code == 404
