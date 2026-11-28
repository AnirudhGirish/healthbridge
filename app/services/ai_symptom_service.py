"""Gemini-powered symptom understanding (supplementary to the rule engine).

The AI maps a patient's free-text description to standardized symptom names
from the medical dataset. It extracts symptoms only - it never diagnoses.
Every AI output is validated against the dataset vocabulary before use, and
callers degrade gracefully when the API is unavailable: the rule-based
assessment is authoritative.
"""
import json

from . import gemini_config
from .dataset_service import get_symptom_vocabulary

# Structured output contract for the Interactions API. Plain string types are
# used instead of JSON-Schema union types (e.g. ["string", "null"]) which the
# API may reject; absence is expressed as an empty string.
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "symptoms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "canonical_symptom": {"type": "string"},
                    "patient_phrase": {"type": "string"},
                    "negated": {"type": "boolean"}
                },
                "required": ["canonical_symptom", "patient_phrase", "negated"]
            }
        },
        "unrecognized_phrases": {"type": "array", "items": {"type": "string"}},
        "body_parts": {"type": "array", "items": {"type": "string"}},
        "duration": {"type": "string"},
        "onset": {"type": "string"},
        "severity": {"type": "string"},
        "other_details": {"type": "array", "items": {"type": "string"}},
        "follow_up_questions": {"type": "array", "items": {"type": "string"}}
    },
    "required": [
        "symptoms",
        "unrecognized_phrases",
        "body_parts",
        "duration",
        "onset",
        "severity",
        "other_details",
        "follow_up_questions"
    ]
}


def understand_symptoms(patient_description):
    """
    Use Gemini to interpret a patient's description and map it to
    standardized dataset symptom names. Extracts symptoms only; it
    never diagnoses diseases.
    """
    patient_description = (patient_description or "").strip()

    if not patient_description:
        raise ValueError("Please enter a symptom description.")

    if len(patient_description) > 3000:
        raise ValueError("Please limit the description to 3000 characters.")

    if not gemini_config.is_configured():
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    vocabulary = get_symptom_vocabulary()
    client = gemini_config.get_client()

    prompt = f"""
You are a medical symptom-language extraction assistant
for a healthcare application.

Your task is ONLY to understand the patient's description
and extract symptoms.

IMPORTANT RULES:

1. Understand natural language, unusual expressions,
   synonyms, and common spelling mistakes.

2. Map symptoms only to exact names from the allowed
   symptom vocabulary below.

3. Never invent a symptom or a disease.

4. Preserve whether a symptom is present or denied.
   For example, "I do not have fever" means fever is negated.

5. Do not infer a disease or provide a diagnosis.

6. Do not assume missing information. Use an empty string
   for duration, onset or severity when the patient did
   not mention them.

7. If a symptom cannot be confidently mapped, put it
   in the unrecognized_phrases field.

8. Extract body location, duration, onset, severity,
   and other details only when the patient provides them.

9. Ask relevant follow-up questions when important
   information is missing.

ALLOWED SYMPTOM VOCABULARY:
{json.dumps(vocabulary)}

PATIENT DESCRIPTION:
{patient_description}
"""

    response = client.interactions.create(
        model=gemini_config.gemini_model_name(),
        input=prompt,
        timeout=60,
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": RESPONSE_SCHEMA
        }
    )

    output_text = (getattr(response, "output_text", None) or "").strip()

    if not output_text:
        raise RuntimeError("Gemini returned an empty response.")

    try:
        result = json.loads(output_text)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Gemini returned invalid JSON: {error}") from error

    # Validate AI output against the dataset vocabulary
    allowed = set(vocabulary)
    validated_symptoms = []

    for item in result.get("symptoms", []):
        if not isinstance(item, dict):
            continue
        canonical = item.get("canonical_symptom")
        if canonical in allowed:
            validated_symptoms.append({
                "canonical_symptom": canonical,
                "patient_phrase": str(item.get("patient_phrase", "")),
                "negated": bool(item.get("negated", False))
            })

    def _strings(key):
        return [
            value for value in result.get(key, [])
            if isinstance(value, str)
        ]

    return {
        "symptoms": validated_symptoms,
        "unrecognized_phrases": _strings("unrecognized_phrases"),
        "body_parts": _strings("body_parts"),
        "duration": result.get("duration") or None,
        "onset": result.get("onset") or None,
        "severity": result.get("severity") or None,
        "other_details": _strings("other_details"),
        "follow_up_questions": _strings("follow_up_questions")
    }


def analyze_patient_symptoms(patient_description):
    """
    Complete supplementary symptom analysis workflow:
    1. Understand the patient's description using Gemini.
    2. Extract symptoms that are actually present.
    3. Match those symptoms against the medical dataset.

    This provides educational possibilities, not a diagnosis.
    """

    # Step 1: Understand the patient's description
    ai_result = understand_symptoms(patient_description)

    # Step 2: Keep only symptoms that are present.
    # Exclude symptoms the patient has denied.
    present_symptoms = [
        item["canonical_symptom"]
        for item in ai_result["symptoms"]
        if not item["negated"]
    ]

    # Step 3: Match symptoms with the disease dataset
    from .dataset_service import match_symptoms

    dataset_result = match_symptoms(present_symptoms)

    # Step 4: Combine both results
    return {
        "extracted_symptoms": ai_result["symptoms"],
        "present_symptoms": present_symptoms,
        "unrecognized_phrases": ai_result["unrecognized_phrases"],
        "body_parts": ai_result["body_parts"],
        "duration": ai_result["duration"],
        "onset": ai_result["onset"],
        "severity": ai_result["severity"],
        "follow_up_questions": ai_result["follow_up_questions"],
        "possible_matches": dataset_result["possible_matches"]
    }


