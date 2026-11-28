from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import FREQUENCIES, Medication, MedicationActivity
from ..services.audit_service import audit
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned, local_now, local_today
from ..utils.validators import clean, parse_date, parse_time

bp = Blueprint("medications", __name__, url_prefix="/medications")


def _fill(med, form):
    """Validate + copy form values. Dosage is whatever the user typed; the app never suggests one."""
    errors = []
    name, dosage = clean(form.get("name"), 150), clean(form.get("dosage"), 100)
    frequency = clean(form.get("frequency"), 50)
    reminder, start, end = parse_time(form.get("reminder_time")), parse_date(form.get("start_date")), parse_date(form.get("end_date"))
    if not name:
        errors.append("Medication name is required.")
    if not dosage:
        errors.append("Dosage is required (enter it exactly as prescribed to you).")
    if frequency not in FREQUENCIES:
        errors.append("Please choose a frequency.")
    if reminder is None:
        errors.append("Please choose a reminder time.")
    if start is None:
        errors.append("Please choose a start date.")
    if form.get("end_date") and end is None:
        errors.append("End date is not valid.")
    if start and end and end < start:
        errors.append("End date cannot be before the start date.")
    if not errors:
        med.name, med.dosage, med.frequency, med.reminder_time = name, dosage, frequency, reminder
        med.start_date, med.end_date, med.notes = start, end, clean(form.get("notes"), 500) or None
    return errors


@bp.route("/")
@patient_required
def index():
    today = local_today()
    meds = Medication.query.filter_by(user_id=current_user.id).order_by(Medication.reminder_time).all()
    active = [m for m in meds if m.end_date is None or m.end_date >= today]
    completed = [m for m in meds if m not in active]
    today_logs = {}
    for a in MedicationActivity.query.filter_by(user_id=current_user.id, activity_date=today).order_by(MedicationActivity.recorded_at):
        today_logs.setdefault(a.medication_id, []).append(a)
    history = MedicationActivity.query.filter_by(user_id=current_user.id) \
        .order_by(MedicationActivity.recorded_at.desc()).limit(100).all()
    return render_template("medications.html", active=active, completed=completed, today_logs=today_logs,
                           history=history, frequencies=FREQUENCIES, today=today)


@bp.route("/add", methods=["POST"])
@patient_required
def add():
    med = Medication(user_id=current_user.id)
    errors = _fill(med, request.form)
    if errors:
        flash(" ".join(errors), "danger")
    else:
        db.session.add(med)
        db.session.flush()
        audit("medication.add", "Medication", med.id)
        db.session.commit()
        flash("Medication added.", "success")
    return redirect(url_for("medications.index"))


@bp.route("/<int:med_id>/edit", methods=["POST"])
@patient_required
def edit(med_id):
    med = get_owned(Medication, med_id)
    errors = _fill(med, request.form)
    if errors:
        db.session.rollback()
        flash(" ".join(errors), "danger")
    else:
        audit("medication.edit", "Medication", med.id)
        db.session.commit()
        flash("Medication updated.", "success")
    return redirect(url_for("medications.index"))


@bp.route("/<int:med_id>/delete", methods=["POST"])
@patient_required
def delete(med_id):
    med = get_owned(Medication, med_id)
    db.session.delete(med)
    audit("medication.delete", "Medication", med_id)
    db.session.commit()
    flash("Medication deleted.", "info")
    return redirect(url_for("medications.index"))


@bp.route("/<int:med_id>/log", methods=["POST"])
@patient_required
def log(med_id):
    med = get_owned(Medication, med_id)
    status = request.form.get("status")
    if status not in ("taken", "missed"):
        flash("Invalid status.", "danger")
    else:
        db.session.add(MedicationActivity(medication_id=med.id, user_id=current_user.id, activity_date=local_today(),
                                          status=status))
        audit(f"medication.{status}", "Medication", med.id)
        db.session.commit()
        flash(f"{med.name} marked as {status}.", "success" if status == "taken" else "warning")
    return redirect(request.form.get("next") if request.form.get("next") in (url_for("dashboard.index"),)
                    else url_for("medications.index"))


@bp.route("/activity/<int:activity_id>/delete", methods=["POST"])
@patient_required
def delete_activity(activity_id):
    act = get_owned(MedicationActivity, activity_id)
    db.session.delete(act)
    db.session.commit()
    flash("Entry removed.", "info")
    return redirect(url_for("medications.index") + "#history")


@bp.route("/api/due")
@patient_required
def due():
    """Medications whose reminder time has arrived today and that have no entry yet (polled by the browser)."""
    current_user.ensure_related()
    if not current_user.profile.notify_medication:
        return jsonify(ok=True, enabled=False, due=[])
    today, now = local_today(), local_now().time()
    logged = {a.medication_id for a in MedicationActivity.query.filter_by(user_id=current_user.id, activity_date=today)}
    due_list = [{"id": m.id, "name": m.name, "dosage": m.dosage, "time": m.reminder_time.strftime("%I:%M %p").lstrip("0")}
                for m in Medication.query.filter_by(user_id=current_user.id).order_by(Medication.reminder_time)
                if m.is_current(today) and m.reminder_time <= now and m.id not in logged and m.frequency != "As needed"]
    return jsonify(ok=True, enabled=True, due=due_list)
