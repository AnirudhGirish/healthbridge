from datetime import datetime, timedelta

from flask import Blueprint, render_template, url_for
from flask_login import current_user

from ..models import (ACTIVE_APPOINTMENT_STATUSES, Appointment, EmergencyRequest, HealthMeasurement, MedicalReport,
                      Medication, MedicationActivity, SymptomAssessment)
from ..utils.decorators import patient_required
from ..utils.timeutil import local_now, local_today
from .history import build_timeline

bp = Blueprint("dashboard", __name__)


@bp.route("/dashboard")
@patient_required
def index():
    uid, today, now = current_user.id, local_today(), local_now()
    current_user.ensure_related()
    upcoming = [a for a in Appointment.query.filter(
        Appointment.patient_id == uid, Appointment.appt_date >= today,
        Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES)).order_by(Appointment.appt_date, Appointment.start_time)
        if (a.appt_date, a.start_time) >= (today, now.time())]
    meds = [m for m in Medication.query.filter_by(user_id=uid).order_by(Medication.reminder_time) if m.is_current(today)]
    logged_today = {a.medication_id: a.status for a in MedicationActivity.query.filter_by(user_id=uid, activity_date=today)
                    .order_by(MedicationActivity.recorded_at)}
    latest = {}
    for field in ("systolic", "glucose", "weight", "heart_rate"):
        latest[field] = (HealthMeasurement.query.filter(HealthMeasurement.user_id == uid,
                                                        getattr(HealthMeasurement, field).isnot(None))
                         .order_by(HealthMeasurement.measured_at.desc()).first())
    mb, ec = current_user.medical_background, current_user.emergency_contact
    report_count = MedicalReport.query.filter_by(user_id=uid).count()
    measurement_count = HealthMeasurement.query.filter_by(user_id=uid).count()
    checklist = [
        ("Add an emergency contact", bool(ec.name and ec.phone), url_for("profile.index") + "#emergency-contact"),
        ("Add your blood group and allergies", bool(mb.blood_group), url_for("profile.index") + "#medical"),
        ("Upload a medical report", report_count > 0, url_for("reports.index")),
        ("Add a medicine you take", Medication.query.filter_by(user_id=uid).count() > 0, url_for("medications.index")),
        ("Log a blood pressure or sugar reading", measurement_count > 0, url_for("health.index")),
    ]
    due_now = [m for m in meds if m.id not in logged_today and m.frequency != "As needed" and m.reminder_time <= now.time()]
    soon = [a for a in upcoming if (datetime.combine(a.appt_date, a.start_time) - now) <= timedelta(hours=24)]
    if not checklist[0][1]:
        next_step = ("Add someone to contact in an emergency", "Hospitals see this contact when you send an SOS.",
                     "Add contact", checklist[0][2])
    elif due_now:
        m = due_now[0]
        next_step = (f"Time for {m.name}", f"{m.dosage}, scheduled at {m.reminder_time.strftime('%I:%M %p').lstrip('0')}.",
                     "Go to today's medicines", "#today")
    elif soon:
        a = soon[0]
        next_step = (f"Appointment with {a.doctor.name}", f"{a.appt_date:%A, %d %B} at {a.start_time.strftime('%I:%M %p').lstrip('0')}.",
                     "View appointment", url_for("appointments.detail", appointment_id=a.id))
    elif not checklist[1][1]:
        next_step = ("Add your blood group and allergies", "Responders need these if you cannot tell them yourself.",
                     "Update profile", checklist[1][2])
    elif report_count == 0:
        next_step = ("Upload your first report", "A blood test, prescription or scan report – HealthBridge reads and files it for you.",
                     "Upload a report", url_for("reports.index"))
    else:
        next_step = ("How are you feeling today?", "Describe any symptoms in your own words to see what they could mean and what to do.",
                     "Check symptoms", url_for("symptoms.new"))
    return render_template(
        "dashboard.html", checklist=checklist, next_step=next_step, due_now={m.id for m in due_now},
        completion=current_user.profile_completion(),
        report_count=report_count,
        upcoming=upcoming, meds=meds, logged_today=logged_today,
        assessments=SymptomAssessment.query.filter_by(user_id=uid).order_by(SymptomAssessment.created_at.desc()).limit(3).all(),
        latest=latest,
        measurement_count=measurement_count,
        open_emergency=EmergencyRequest.query.filter(EmergencyRequest.user_id == uid,
                                                     EmergencyRequest.status.in_(("open", "acknowledged", "in_progress"))).first(),
        activity=build_timeline(uid, limit_each=5)[:8])
