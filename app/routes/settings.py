import json

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, logout_user

from ..extensions import db, limiter
from ..models import (Appointment, EmergencyRequest, HealthMeasurement, MedicalReport, Medication, SymptomAssessment,
                      User)
from ..services import storage_service
from ..services.audit_service import audit
from ..utils.validators import password_problems

bp = Blueprint("settings", __name__, url_prefix="/settings")


@bp.route("/")
@login_required
def index():
    current_user.ensure_related()
    db.session.commit()
    return render_template("settings.html", p=current_user.profile)


@bp.route("/password", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def password():
    current, new = request.form.get("current_password", ""), request.form.get("new_password", "")
    problems = password_problems(new)
    if not current_user.check_password(current):
        flash("Your current password is incorrect.", "danger")
    elif problems:
        flash("New password needs " + ", ".join(problems) + ".", "danger")
    elif new != request.form.get("confirm_password", ""):
        flash("New passwords do not match.", "danger")
    elif new == current:
        flash("The new password must be different from the current one.", "danger")
    else:
        current_user.set_password(new)
        audit("settings.password_change", "User", current_user.id)
        db.session.commit()
        flash("Password changed.", "success")
    return redirect(url_for("settings.index") + "#password")


@bp.route("/preferences", methods=["POST"])
@login_required
def preferences():
    p = current_user.ensure_related().profile
    section = request.form.get("section")
    if section == "notifications":
        p.notify_medication = bool(request.form.get("notify_medication"))
        p.notify_appointments = bool(request.form.get("notify_appointments"))
        p.notify_email = bool(request.form.get("notify_email"))
    elif section == "privacy":
        p.share_medical_in_emergency = bool(request.form.get("share_medical_in_emergency"))
        p.share_phone_with_doctors = bool(request.form.get("share_phone_with_doctors"))
    audit(f"settings.{section}", "User", current_user.id)
    db.session.commit()
    flash("Preferences saved.", "success")
    return redirect(url_for("settings.index") + f"#{section}")


@bp.route("/export")
@login_required
def export():
    """Download everything stored about the logged-in user as JSON."""
    u = current_user.ensure_related()
    uid = u.id
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    data = {
        "account": {"full_name": u.full_name, "email": u.email, "phone": u.phone, "date_of_birth": iso(u.date_of_birth),
                    "gender": u.profile.gender, "address": u.profile.address, "created_at": iso(u.created_at)},
        "medical_background": {"blood_group": u.medical_background.blood_group, "conditions": u.medical_background.conditions,
                               "allergies": u.medical_background.allergies,
                               "current_medications": u.medical_background.current_medications,
                               "medical_history": u.medical_background.medical_history},
        "emergency_contact": {"name": u.emergency_contact.name, "phone": u.emergency_contact.phone,
                              "relationship": u.emergency_contact.relationship},
        "symptom_assessments": [{"created_at": iso(a.created_at), "description": a.description, "risk_level": a.risk_level,
                                 "recognized_symptoms": a.recognized_symptoms,
                                 "possible_conditions": [r.condition_name for r in a.results]}
                                for a in SymptomAssessment.query.filter_by(user_id=uid)],
        "reports": [{"uploaded_at": iso(r.created_at), "filename": r.original_filename, "category": r.category,
                     "patient_name": r.patient_name, "report_date": iso(r.report_date) or r.report_date_text,
                     "details": r.structured_data, "text": r.display_text, "values": [{"test": x.test_name, "value": x.value, "unit": x.unit,
                                                         "reference_range": x.reference_range, "status": x.flag,
                                                         "verified": x.is_verified}
                                                        for x in r.results]}
                    for r in MedicalReport.query.filter_by(user_id=uid)],
        "appointments": [{"date": iso(a.appt_date), "time": iso(a.start_time), "doctor": a.doctor.name, "status": a.status,
                          "reason": a.reason} for a in Appointment.query.filter_by(patient_id=uid)],
        "medications": [{"name": m.name, "dosage": m.dosage, "frequency": m.frequency, "reminder_time": iso(m.reminder_time),
                         "start_date": iso(m.start_date), "end_date": iso(m.end_date),
                         "activity": [{"date": iso(x.activity_date), "status": x.status} for x in m.activities]}
                        for m in Medication.query.filter_by(user_id=uid)],
        "health_measurements": [{"measured_at": iso(h.measured_at), "systolic": h.systolic, "diastolic": h.diastolic,
                                 "glucose_mg_dl": num(h.glucose), "weight_kg": num(h.weight), "heart_rate": h.heart_rate,
                                 "notes": h.notes} for h in HealthMeasurement.query.filter_by(user_id=uid)],
        "emergency_requests": [{"created_at": iso(e.created_at), "status": e.status, "location": e.location_text}
                               for e in EmergencyRequest.query.filter_by(user_id=uid)],
    }
    audit("settings.export", "User", uid, commit=True)
    return Response(json.dumps(data, indent=2, ensure_ascii=False), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=healthbridge-my-data.json"})


@bp.route("/delete-account", methods=["POST"])
@login_required
@limiter.limit("5 per hour")
def delete_account():
    if not current_user.check_password(request.form.get("password", "")):
        flash("Password incorrect. Your account was not deleted.", "danger")
        return redirect(url_for("settings.index") + "#account")
    if current_user.role == "admin" and User.query.filter_by(role="admin", is_active=True).count() <= 1:
        flash("You are the only administrator, so this account cannot be deleted.", "warning")
        return redirect(url_for("settings.index") + "#account")
    uid = current_user.id
    user = db.session.get(User, uid)
    keys = {}
    for r in MedicalReport.query.filter_by(user_id=uid):
        keys.setdefault(r.storage_backend or "local", []).append(f"{uid}/{r.stored_filename}")
    logout_user()
    storage_service.delete_user_files(uid, keys)
    db.session.delete(user)
    audit("settings.account_deleted", "User", uid, user_id=None)
    db.session.commit()
    flash("Your account and all associated records have been permanently deleted.", "info")
    return redirect(url_for("main.index"))
