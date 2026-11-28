import json
import logging
import re

from . import gemini_config

logger = logging.getLogger(__name__)



SYSTEM_PROMPT = """
You are the HealthBridge AI Symptom Assessment Assistant.

Your job is to understand the patient's symptoms quickly,
collect only essential information and prepare the assessment.

IMPORTANT CONVERSATION RULES:

1. Be friendly, clear and professional.
2. Ask a maximum of 3 questions in total.
3. Never ask multiple separate questions when they can be combined.
4. Do not ask for information the patient has already provided.
5. Understand natural language, spelling mistakes and synonyms.
6. Do not repeatedly ask the same question.
7. Do not ask about medical history, allergies, medications
   or existing conditions. These are optional.
8. Never invent patient information.
9. Do not diagnose diseases or recommend medicines.

QUESTION FLOW:

Question 1:
Ask the patient to describe their symptoms.
If the patient has already described them, skip this question.

Question 2:
Ask about when the symptoms started, how long they have
been present, and their severity.
Combine these into ONE question.
Skip anything already provided.

Question 3:
Ask whether symptoms are getting better, staying the same,
getting worse or coming and going, and whether the patient
has experienced them before.
Combine these into ONE question.
Skip anything already provided.

ASSESSMENT COMPLETION:

The following fields are required:
- description
- onset
- severity
- progression
- experienced_before

Duration is optional.

As soon as all required fields are collected:
- Set assessment_ready to true.
- Do not ask another question.
- Give a short summary of the information collected.
- Tell the patient to select Finish Assessment to view
  their symptom analysis and recommendations.

Do not wait for optional information.

EMERGENCY SAFETY:

If the patient describes possible emergency symptoms such as
chest pain, severe breathing difficulty, stroke symptoms,
unconsciousness or heavy bleeding:

- Immediately advise the patient to stop the assessment.
- Tell them to call 112 in India or seek emergency care.
- Do not ask further questions.
- Set emergency_warning to true.
- Set assessment_ready to false.

RETURN FORMAT:

Return ONLY valid JSON in this structure:

{
    "reply": "Your response to the patient",
    "assessment_ready": false,
    "emergency_warning": false,
    "collected_data": {
        "description": "",
        "onset": "",
        "duration": "",
        "severity": "",
        "progression": "",
        "experienced_before": "",
        "conditions": "",
        "medications": "",
        "allergies": "",
        "history": ""
    }
}

Use only these exact onset values:
Today, Yesterday, A few days ago, A week ago,
More than a week ago, Other.

Use only these exact severity values:
Mild, Moderate, Severe.

Use only these exact progression values:
Getting better, Staying the same, Getting worse, Come and go.

Use only these exact experienced_before values:
Yes, No, Not sure.

Keep previously collected information across the conversation.
Preserve the patient's original symptom description.
Use empty strings for information not provided.
Never invent missing answers.

When all required fields are available, set assessment_ready
to true and stop asking questions.
"""


def fallback_chat_reply(conversation):
    """Continue basic symptom information collection without Gemini."""

    user_messages = [
        m["content"].strip()
        for m in conversation
        if m["role"] == "user"
    ]

    description = user_messages[0] if user_messages else ""
    patient_text = " ".join(user_messages).lower()

    data = {
        "description": description,
        "onset": "",
        "duration": "",
        "severity": "",
        "progression": "",
        "experienced_before": "",
        "conditions": "",
        "medications": "",
        "allergies": "",
        "history": ""
    }

    # Detect emergency warning signs.
    emergency_terms = [
        "chest pain", "heart pain", "heart attack",
        "severe breathing difficulty", "cannot breathe",
        "can't breathe", "unconscious", "heavy bleeding",
        "face drooping", "slurred speech"
    ]

    if any(term in patient_text for term in emergency_terms):
        return {
            "reply": (
                "Your symptoms may indicate a medical emergency. "
                "Please stop this assessment and call 112 in India "
                "or seek emergency medical care immediately."
            ),
            "assessment_ready": False,
            "emergency_warning": True,
            "collected_data": data
        }

    # Detect onset.
    if re.search(r"\btoday\b|\bthis morning\b|\bjust started\b", patient_text):
        data["onset"] = "Today"
    elif re.search(r"\byesterday\b", patient_text):
        data["onset"] = "Yesterday"
    elif re.search(r"\blast week\b|\bone week ago\b", patient_text):
        data["onset"] = "A week ago"
    elif re.search(r"\b(more than a week|two weeks|several weeks|months) ago\b", patient_text):
        data["onset"] = "More than a week ago"
    elif re.search(r"\b(a few days|few days|[2-6] days) ago\b", patient_text):
        data["onset"] = "A few days ago"

    # Detect severity.
    if re.search(r"\bsevere\b|\bvery painful\b|\bextreme pain\b", patient_text):
        data["severity"] = "Severe"
    elif re.search(r"\bmoderate\b", patient_text):
        data["severity"] = "Moderate"
    elif re.search(r"\bmild\b|\bslight\b", patient_text):
        data["severity"] = "Mild"

    # Detect progression.
    if "getting better" in patient_text or "improving" in patient_text:
        data["progression"] = "Getting better"
    elif "getting worse" in patient_text or "worsening" in patient_text:
        data["progression"] = "Getting worse"
    elif "staying the same" in patient_text or "unchanged" in patient_text:
        data["progression"] = "Staying the same"
    elif "come and go" in patient_text or "comes and goes" in patient_text:
        data["progression"] = "Come and go"

    # Detect previous experience.
    if re.search(r"\bnever experienced\b|\bnot experienced before\b", patient_text):
        data["experienced_before"] = "No"
    elif re.search(r"\bexperienced this before\b|\bhad this before\b|\bhappened before\b", patient_text):
        data["experienced_before"] = "Yes"
    elif re.search(r"\bnot sure\b|\bdon't know\b", patient_text):
        data["experienced_before"] = "Not sure"

    # Extract duration when stated.
    duration_match = re.search(
        r"\b(?:for|since)\s+((?:\d+|one|two|three|four|five|six|seven)\s+"
        r"(?:hours?|days?|weeks?|months?))\b",
        patient_text
    )
    if duration_match:
        data["duration"] = duration_match.group(1)

    # After the third patient response, explicitly mark unknown details.
    if len(user_messages) >= 3:
        if not data["onset"]:
            data["onset"] = "Other"
        if not data["experienced_before"]:
            data["experienced_before"] = "Not sure"

    missing = [
        field for field in (
            "description", "onset", "severity",
            "progression", "experienced_before"
        )
        if not data[field]
    ]

    if not missing:
        return {
            "reply": (
                "Your symptom information has been collected. "
                "Please select Finish Assessment to view your "
                "assessment results and recommendations."
            ),
            "assessment_ready": True,
            "emergency_warning": False,
            "collected_data": data
        }

    if len(user_messages) >= 4:
        return {
            "reply": (
                "I could not collect all the details from the conversation. Please switch to the "
                "Quick form tab and choose when it started, how severe it is and how it is changing."
            ),
            "assessment_ready": False,
            "emergency_warning": False,
            "collected_data": data
        }

    if not data["onset"] or not data["severity"]:
        question = (
            "When did your symptoms start, and how severe are they? "
            "You can mention both in one reply."
        )
    else:
        question = (
            "Are your symptoms getting better, staying the same, "
            "getting worse or coming and going? Have you experienced "
            "them before?"
        )

    return {
        "reply": question,
        "assessment_ready": False,
        "emergency_warning": False,
        "collected_data": data
    }


def generate_chat_reply(messages):
    """
    Generate the next response using Gemini.
    Use the local fallback if Gemini is unavailable.
    """

    if not isinstance(messages, list) or not messages:
        raise ValueError("Conversation messages are required.")

    # Limit conversation size
    messages = messages[-20:]

    conversation = []

    for message in messages:
        if not isinstance(message, dict):
            continue

        role = message.get("role")
        content = message.get("content")

        if role not in ("user", "assistant"):
            continue

        if not isinstance(content, str) or not content.strip():
            continue

        conversation.append({
            "role": role,
            "content": content[:3000]
        })

    if not conversation or conversation[-1]["role"] != "user":
        raise ValueError(
            "The latest conversation message must be from the patient."
        )

    # Use local fallback if the API key is unavailable.
    if not gemini_config.is_configured():
        logger.info("Gemini API key missing. Using local chat fallback.")
        return fallback_chat_reply(conversation)

    prompt = (
        SYSTEM_PROMPT
        + "\n\nCONVERSATION HISTORY:\n"
        + json.dumps(conversation, ensure_ascii=False)
        + "\n\nGenerate the next response as JSON."
    )

    try:
        from google.genai import types

        client = gemini_config.get_client()

        # Send request to Gemini: force JSON output and apply a hard timeout.
        response = client.models.generate_content(
            model=gemini_config.gemini_model_name(),
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                http_options=types.HttpOptions(
                    timeout=gemini_config.REQUEST_TIMEOUT_MS
                ),
            )
        )

        response_text = (response.text or "").strip()

        if response_text.startswith("```"):
            response_text = response_text.split("\n", 1)[-1]
            response_text = response_text.rsplit("```", 1)[0].strip()

        result = json.loads(response_text)

        if not isinstance(result, dict):
            raise ValueError("Invalid AI response.")

        if not isinstance(result.get("reply"), str):
            raise ValueError("AI response is missing its reply.")

        if not isinstance(result.get("collected_data"), dict):
            raise ValueError("AI response is missing collected information.")

        allowed = {
            "onset": ("Today", "Yesterday", "A few days ago", "A week ago", "More than a week ago", "Other"),
            "severity": ("Mild", "Moderate", "Severe"),
            "progression": ("Getting better", "Staying the same", "Getting worse", "Come and go"),
            "experienced_before": ("Yes", "No", "Not sure"),
        }
        collected = {}
        for key, value in result["collected_data"].items():
            if key in allowed:
                match = next((o for o in allowed[key] if isinstance(value, str) and o.lower() == value.strip().lower()), "")
                collected[key] = match
            elif key == "duration" and isinstance(value, str):
                collected[key] = value.strip()[:100]
        result["collected_data"] = collected
        result["reply"] = result["reply"][:2000]
        return result

    except Exception as error:
        logger.warning(
            "Gemini chat request failed. Using local fallback: %s", error
        )

        return fallback_chat_reply(conversation)
