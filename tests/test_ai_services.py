"""Tests for the Gemini AI services and their graceful degradation.

All Gemini calls are mocked or disabled so the suite is hermetic (no network).
"""
import json

import pytest

from app.services import ai_symptom_service, dataset_service, gemini_config, symptom_chat_service
from app.services.dataset_service import get_symptom_vocabulary, match_symptoms


class FakeInteractionsResponse:
    def __init__(self, output_text):
        self.output_text = output_text


class FakeInteractions:
    def __init__(self, output_text):
        self.output_text = output_text
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return FakeInteractionsResponse(self.output_text)


class FakeModels:
    def __init__(self, text):
        self.text = text

    def generate_content(self, **kwargs):
        return type("R", (), {"text": self.text})()


class FakeClient:
    def __init__(self, interactions=None, models=None):
        self.interactions = interactions
        self.models = models


@pytest.fixture()
def with_fake_interactions(monkeypatch):
    def install(output_text):
        fake = FakeInteractions(output_text)
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
        monkeypatch.setattr(gemini_config, "get_client", lambda: FakeClient(interactions=fake))
        return fake
    return install


def test_vocabulary_comes_from_database(dataset):
    vocab = get_symptom_vocabulary()
    assert set(vocab) >= {"fever", "headache", "foot or toe pain", "cough"}
    assert "diseases" not in vocab
    assert all(isinstance(v, str) for v in vocab)


def test_match_symptoms_reports_known_and_unknown(dataset):
    result = match_symptoms(["foot or toe pain", "totally made up symptom"])
    assert result["recognized_symptoms"] == ["foot or toe pain"]
    assert result["unrecognized_symptoms"] == ["totally made up symptom"]
    assert result["possible_matches"]
    top = result["possible_matches"][0]
    assert top["disease"] == "dengue" and top["matched_symptom_count"] == 1


def test_dataset_import_from_csv_is_idempotent(app, tmp_path, monkeypatch):
    from app.services import dataset_service
    csv = tmp_path / "mini.csv"
    csv.write_text("diseases,fever,headache,cough\ndengue,1,1,0\nflu,1,0,1\nflu,1,0,1\n")
    stats = dataset_service.import_symptom_dataset(str(csv))
    assert stats["symptoms"] == 3 and stats["records"] == 2
    assert stats["skipped_duplicates"] == 1          # the duplicated 'flu' row
    assert dataset_service.get_symptom_vocabulary() == ["cough", "fever", "headache"]
    result = dataset_service.match_symptoms(["fever", "cough"])
    assert result["recognized_symptoms"] == ["fever", "cough"]
    assert result["possible_matches"][0]["disease"] == "flu"
    assert result["possible_matches"][0]["matching_records"] == 1
    # re-running the same import adds nothing (all three rows now exist)
    stats2 = dataset_service.import_symptom_dataset(str(csv))
    assert stats2["records"] == 0 and stats2["skipped_duplicates"] == 3


def test_understand_symptoms_drops_invented_symptoms(with_fake_interactions, dataset):
    payload = {
        "symptoms": [
            {"canonical_symptom": "foot or toe pain", "patient_phrase": "toe hurts", "negated": False},
            {"canonical_symptom": "not a real symptom", "patient_phrase": "x", "negated": False},
        ],
        "unrecognized_phrases": ["burning"],
        "body_parts": ["toe"],
        "duration": "",
        "onset": "since yesterday",
        "severity": "",
        "other_details": [],
        "follow_up_questions": ["since when?"],
    }
    fake = with_fake_interactions(json.dumps(payload))
    result = ai_symptom_service.understand_symptoms("my toe hurts")
    assert [s["canonical_symptom"] for s in result["symptoms"]] == ["foot or toe pain"]
    assert result["duration"] is None
    assert result["onset"] == "since yesterday"
    assert fake.kwargs["response_format"]["mime_type"] == "application/json"


def test_understand_symptoms_rejects_invalid_json(with_fake_interactions, app):
    with_fake_interactions("this is not json at all")
    with pytest.raises(RuntimeError, match="invalid JSON"):
        ai_symptom_service.understand_symptoms("my toe hurts")


def test_understand_symptoms_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        ai_symptom_service.understand_symptoms("my toe hurts")


def test_analyze_patient_symptoms_ignores_negated(with_fake_interactions, dataset):
    payload = {
        "symptoms": [
            {"canonical_symptom": "foot or toe pain", "patient_phrase": "toe hurts", "negated": False},
            {"canonical_symptom": "fever", "patient_phrase": "no fever", "negated": True},
        ],
        "unrecognized_phrases": [], "body_parts": [], "duration": "",
        "onset": "", "severity": "", "other_details": [], "follow_up_questions": [],
    }
    with_fake_interactions(json.dumps(payload))
    result = ai_symptom_service.analyze_patient_symptoms("toe pain, no fever")
    assert result["present_symptoms"] == ["foot or toe pain"]
    assert result["possible_matches"]


def test_chat_reply_uses_local_fallback_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = symptom_chat_service.generate_chat_reply(
        [{"role": "user", "content": "I have a mild headache since today"}]
    )
    assert isinstance(result["reply"], str) and result["reply"]
    assert result["collected_data"]["description"] == "I have a mild headache since today"
    assert result["emergency_warning"] is False


def test_chat_reply_falls_back_when_ai_output_invalid(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        gemini_config, "get_client",
        lambda: FakeClient(models=FakeModels("this is not json")),
    )
    result = symptom_chat_service.generate_chat_reply(
        [{"role": "user", "content": "I have a mild headache"}]
    )
    assert isinstance(result["reply"], str)


def test_chat_service_rejects_invalid_conversation():
    with pytest.raises(ValueError):
        symptom_chat_service.generate_chat_reply([])


def test_chat_route_emergency_short_circuits_before_ai(pclient, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    response = pclient.post("/symptoms/chat", json={
        "messages": [{"role": "user", "content": "I have crushing chest pain and can't breathe"}]
    })
    body = response.get_json()
    assert response.status_code == 200
    assert body["ok"] and body["emergency_warning"] is True
    assert "112" in body["reply"]


def test_chat_route_works_with_local_fallback(pclient, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    response = pclient.post("/symptoms/chat", json={
        "messages": [{"role": "user", "content": "I have a mild headache since today"}]
    })
    body = response.get_json()
    assert response.status_code == 200
    assert body["ok"] and body["reply"] and isinstance(body["collected_data"], dict)


def test_assess_route_survives_ai_unavailable(pclient, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    data = {
        "description": "fever and headache for two days",
        "onset": "A few days ago", "severity": "Mild", "progression": "Staying the same",
        "experienced_before": "No", "conditions": "", "medications": "", "allergies": "", "history": "",
    }
    response = pclient.post("/symptoms/assess", data=data)
    assert response.status_code == 302
    from app.models import SymptomAssessment
    a = SymptomAssessment.query.order_by(SymptomAssessment.id.desc()).first()
    assert a.ai_analysis["status"] == "unavailable"
    assert a.risk_level


def test_assess_route_records_completed_ai(pclient, monkeypatch):
    monkeypatch.setattr(
        ai_symptom_service, "analyze_patient_symptoms",
        lambda text: {"present_symptoms": ["fever"], "possible_matches": [{"disease": "dengue"}]},
    )
    data = {
        "description": "fever and body pain",
        "onset": "Today", "severity": "Mild", "progression": "Staying the same",
        "experienced_before": "No", "conditions": "", "medications": "", "allergies": "", "history": "",
    }
    response = pclient.post("/symptoms/assess", data=data)
    assert response.status_code == 302
    from app.models import SymptomAssessment
    a = SymptomAssessment.query.order_by(SymptomAssessment.id.desc()).first()
    assert a.ai_analysis["status"] == "completed"
    assert a.ai_analysis["possible_matches"] == [{"disease": "dengue"}]


# ---- medical reference retrieval (live web grounding, cached) ------------------

def test_medical_reference_none_without_key(app, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    from app.services import medical_reference_service as mrs
    assert mrs.get_medical_reference("burning feet") is None


def test_medical_reference_retrieved_and_cached(app, monkeypatch):
    from types import SimpleNamespace

    from app.models import MedicalReference
    from app.services import gemini_config
    from app.services import medical_reference_service as mrs

    class FakeModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(
                text='{"overview": "Burning feet can have many causes.", "possible_causes": ["nerve irritation"], '
                     '"associated_symptoms": ["numbness"], "warning_signs": ["sudden weakness"], '
                     '"next_steps": ["see a doctor if it persists"]}',
                candidates=[SimpleNamespace(grounding_metadata=SimpleNamespace(grounding_chunks=[
                    SimpleNamespace(web=SimpleNamespace(
                        uri="https://medlineplus.gov/burningfeet", title="MedlinePlus: Burning feet"))
                ]))],
            )

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemini_config, "get_client",
                        lambda: SimpleNamespace(models=FakeModels()))

    result = mrs.get_medical_reference("burning feet")
    assert result and result["cached"] is False
    assert "Burning feet" in result["payload"]["overview"]
    assert result["sources"] and "medlineplus.gov" in result["sources"][0]["url"]
    assert MedicalReference.query.count() == 1

    # The second call must be served from the database cache, not the API:
    class BoomModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("the API must not be called for a cached term")

    monkeypatch.setattr(gemini_config, "get_client",
                        lambda: SimpleNamespace(models=BoomModels()))
    cached = mrs.get_medical_reference("Burning Feet")  # case-insensitive lookup
    assert cached and cached["cached"] is True
    assert cached["payload"]["overview"] == result["payload"]["overview"]
    assert cached["sources"][0]["url"].endswith("burningfeet")
