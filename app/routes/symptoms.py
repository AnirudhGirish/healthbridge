import re

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..data import symptom_knowledge as kb
from ..extensions import db, limiter
from ..models import AssessmentResult, SymptomAssessment
from ..services import gemini_config
from ..services import symptom_service as svc
from ..services.audit_service import audit
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned
from ..utils.validators import clean

bp = Blueprint("symptoms", __name__, url_prefix="/symptoms")


@bp.route("/chat", methods=["POST"])
@patient_required
@limiter.limit("20 per hour")
def chat():
    data = request.get_json(silent=True) or {}
    messages = data.get("messages")

    if not isinstance(messages, list) or not messages:
        return jsonify(ok=False, error="Please enter a message."), 400

    if len(messages) > 20:
        return jsonify(ok=False, error="Conversation is too long. Please start a new chat."), 400

    if any(
        not isinstance(message, dict)
        or message.get("role") not in ("user", "assistant")
        or not isinstance(message.get("content"), str)
        or len(message["content"]) > 3000
        for message in messages
    ):
        return jsonify(ok=False, error="Invalid conversation message."), 400

    if messages[-1].get("role") != "user":
        return jsonify(ok=False, error="Please send a new message."), 400

    # Run the existing safety engine on the patient's messages.
    patient_text = " ".join(
        message["content"]
        for message in messages
        if message.get("role") == "user"
    )

    safety_check = svc.assess(
        patient_text,
        severity=None
    )

    if safety_check["risk_level"] == "Urgent":
        return jsonify(
            ok=True,
            reply="Your symptoms may indicate an emergency. Please stop this assessment and call 112 immediately or seek emergency medical care.",
            assessment_ready=False,
            emergency_warning=True,
            collected_data={}
        )

    try:
        from ..services.symptom_chat_service import generate_chat_reply

        result = generate_chat_reply(messages)

        collected = result.get("collected_data")

        if not isinstance(collected, dict):
            raise ValueError("Invalid collected symptom information.")

        return jsonify(
            ok=True,
            reply=result["reply"],
            assessment_ready=result.get("assessment_ready") is True,
            emergency_warning=result.get("emergency_warning") is True,
            collected_data=collected
        )

    except Exception:
        current_app.logger.exception("Symptom chatbot request failed")
        return jsonify(
            ok=False,
            error="The AI assistant is temporarily unavailable. Please try again."
        ), 503


NON_MEDICAL_WORDS = set("""cannot could would should explain unusual strange weird something anything thing things
really feels felt like kind sort maybe think thought know does doesn't didn't since because about around always never
sometimes often every everything little bit very much more most there their them they this that what when where which
while with without would your yours mine have having been being keep keeps going getting happen happens happening
someone people body part parts side whole lots time times""".split())


def _reference_terms(description, out, ai_analysis):
    """[(term, with_ai_summary)] - at most 4 lookups per assessment."""
    terms = []
    unrecognised = []
    if isinstance(ai_analysis, dict) and ai_analysis.get("status") == "completed":
        unrecognised = [p.strip() for p in ai_analysis.get("unrecognized_phrases", []) if isinstance(p, str) and p.strip()]
    elif out.get("is_uncertain"):
        capitalised = {w.lower() for w in re.findall(r"\b[A-Z][a-z]+\b", description)}
        words = [w for w in out.get("unrecognized_terms", [])
                 if w not in capitalised and len(w) > 3 and w not in NON_MEDICAL_WORDS]
        if words:
            unrecognised = [" ".join(words[:3])]
    for phrase in unrecognised[:2]:
        terms.append((phrase[:80], True))
    for s in (out.get("recognized_symptoms") or [])[:2]:
        terms.append((s["label"], False))
    seen, unique = set(), []
    for term, ai in terms:
        if term.lower() not in seen:
            seen.add(term.lower())
            unique.append((term, ai))
    return unique[:4]


def _collect_references(description, out, ai_analysis):
    from ..services import medical_reference_service

    refs = []
    for term, with_ai in _reference_terms(description, out, ai_analysis):
        try:
            ref = medical_reference_service.get_medical_reference(term, with_ai=with_ai)
        except Exception:  # noqa: BLE001 - references are supplementary
            current_app.logger.warning("Medical reference retrieval failed", exc_info=True)
            ref = None
        if ref:
            ref["kind"] = "unrecognised" if with_ai else "recognised"
            refs.append(ref)
    return refs


@bp.route("/")
@patient_required
def new():
    mb = current_user.ensure_related().medical_background
    return render_template("symptoms/new.html", mb=mb, onset=svc.ONSET_OPTIONS, severity=svc.SEVERITY_OPTIONS,
                           progression=svc.PROGRESSION_OPTIONS, before=svc.BEFORE_OPTIONS, form={}, errors={},
                           ai_chat=gemini_config.is_configured())


@bp.route("/assess", methods=["POST"])
@patient_required
@limiter.limit("30 per hour")
def assess():
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}
    f = {k: clean(data.get(k), n) for k, n in (("description", 3000), ("onset", 40), ("onset_other", 60), ("duration", 100),
                                                ("severity", 20), ("progression", 30), ("experienced_before", 10),
                                                ("conditions", 2000), ("medications", 2000), ("allergies", 2000),
                                                ("history", 3000))}
    errors = {}
    if len(f["description"]) < 3:
        errors["description"] = "Please describe your symptoms in a few words."
    elif not any(c.isalpha() for c in f["description"]):
        errors["description"] = "Please describe your symptoms using words."
    if f["onset"] not in svc.ONSET_OPTIONS:
        errors["onset"] = "Please tell us when your symptoms started."
    if f["severity"] not in svc.SEVERITY_OPTIONS:
        errors["severity"] = "Please choose how severe your symptoms are."
    if f["progression"] not in svc.PROGRESSION_OPTIONS:
        errors["progression"] = "Please choose how your symptoms are changing."
    if f["experienced_before"] not in svc.BEFORE_OPTIONS:
        errors["experienced_before"] = "Please choose an option."
    if errors:
        if request.is_json:
            return jsonify(ok=False, errors=errors), 400
        return render_template("symptoms/new.html", mb=current_user.ensure_related().medical_background,
                               onset=svc.ONSET_OPTIONS, severity=svc.SEVERITY_OPTIONS,
                               progression=svc.PROGRESSION_OPTIONS, before=svc.BEFORE_OPTIONS, form=f, errors=errors,
                               ai_chat=gemini_config.is_configured()), 400

    out = svc.assess(f["description"], onset=f["onset"], duration=f["duration"], severity=f["severity"],
                     progression=f["progression"], experienced_before=f["experienced_before"],
                     conditions=f["conditions"], medications=f["medications"], allergies=f["allergies"],
                     history=f["history"], age=current_user.age)
    # Supplementary Gemini AI analysis. The rule-based risk assessment above remains authoritative:
    # emergencies were already detected locally and nothing the AI returns can lower the risk level.
    ai_analysis = None

    try:
        from ..services.ai_symptom_service import analyze_patient_symptoms

        ai_analysis = analyze_patient_symptoms(f["description"])
        ai_analysis["status"] = "completed"

    except Exception as exc:  # missing key, quota, timeout or invalid reply -> local engine only
        current_app.logger.warning("Gemini symptom analysis unavailable: %s", exc)
        ai_analysis = {
            "status": "unavailable",
            "message": "AI symptom analysis is temporarily unavailable."
        }

    # Live medical reference retrieval (MedlinePlus + optional grounded AI summary).
    # PRIVACY: only short medical terms are sent - symptom names the engine recognised,
    # phrases the AI flagged as unrecognised symptoms, or (without AI) single leftover
    # words that are not capitalised in the original text (so no proper names).
    # The patient's own description is never sent.
    references = _collect_references(f["description"], out, ai_analysis)
    if references:
        ai_analysis["references"] = references
    onset = f["onset"] if f["onset"] != "Other" or not f["onset_other"] else f"Other: {f['onset_other']}"
    a = SymptomAssessment(
        user_id=current_user.id, description=f["description"], onset=onset[:40], duration=f["duration"] or None,
        severity=f["severity"], progression=f["progression"], experienced_before=f["experienced_before"],
        conditions=f["conditions"] or None, medications=f["medications"] or None, allergies=f["allergies"] or None,
        history=f["history"] or None, risk_level=out["risk_level"], is_uncertain=out["is_uncertain"],
        recognized_symptoms=out["recognized_symptoms"], negated_symptoms=out["negated_symptoms"],
        red_flags=out["red_flags"], risk_reasons=out["risk_reasons"], recommendations=out["recommendations"],
        engine_version=out["engine_version"], ai_analysis=ai_analysis)
    for rank, c in enumerate(out["conditions"], 1):
        a.results.append(AssessmentResult(rank=rank, **c))
    db.session.add(a)
    db.session.flush()
    audit("symptoms.assess", "SymptomAssessment", a.id, f"risk={a.risk_level}")
    db.session.commit()
    url = url_for("symptoms.detail", assessment_id=a.id)
    if request.is_json:
        return jsonify(ok=True, id=a.id, risk_level=a.risk_level, redirect=url)
    return redirect(url)


@bp.route("/<int:assessment_id>")
@patient_required
def detail(assessment_id):
    a = get_owned(SymptomAssessment, assessment_id)
    return render_template("symptoms/result.html", a=a, sources=kb.SOURCES)


@bp.route("/history")
@patient_required
def history():
    items = SymptomAssessment.query.filter_by(user_id=current_user.id).order_by(SymptomAssessment.created_at.desc()).all()
    return render_template("symptoms/history.html", items=items)


@bp.route("/<int:assessment_id>/delete", methods=["POST"])
@patient_required
def delete(assessment_id):
    a = get_owned(SymptomAssessment, assessment_id)
    db.session.delete(a)
    audit("symptoms.delete", "SymptomAssessment", assessment_id)
    db.session.commit()
    flash("Assessment deleted.", "info")
    return redirect(url_for("symptoms.history"))
