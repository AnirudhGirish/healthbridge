from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import WEEKDAYS, Appointment, Doctor, DoctorAvailability
from ..services import appointment_service as appts
from ..services.audit_service import audit, notify
from ..utils.decorators import doctor_required
from ..utils.validators import clean, parse_number, parse_time

bp = Blueprint("doctor_portal", __name__, url_prefix="/doctor")


def _me():
    doctor = Doctor.query.filter_by(user_id=current_user.id).first()
    if doctor is None:
        abort(403)
    return doctor


def patient_view(appt):
    """The only patient details a doctor may see: name, the reason given, and the phone number if shared."""
    p = appt.patient
    p.ensure_related()
    return {"name": p.full_name, "phone": p.phone if p.profile.share_phone_with_doctors else None}


@bp.route("/")
@doctor_required
def index():
    doctor = _me()
    all_appts = Appointment.query.filter_by(doctor_id=doctor.id).order_by(Appointment.appt_date, Appointment.start_time).all()
    requests_ = [a for a in all_appts if a.status == "pending" and not appts.is_past(a)]
    upcoming = [a for a in all_appts if a.status == "confirmed" and not appts.is_past(a)]
    to_complete = [a for a in all_appts if a.status == "confirmed" and appts.is_past(a)]
    completed = [a for a in reversed(all_appts) if a.status == "completed"]
    other = [a for a in reversed(all_appts) if a.status in ("rejected", "cancelled") or (a.status == "pending" and appts.is_past(a))]
    db.session.commit()
    return render_template("doctor/dashboard.html", doctor=doctor, requests=requests_, upcoming=upcoming,
                           to_complete=to_complete, completed=completed, other=other[:30], weekdays=WEEKDAYS,
                           patient_view=patient_view)


@bp.route("/appointments/<int:appointment_id>/<action>", methods=["POST"])
@doctor_required
def act(appointment_id, action):
    doctor = _me()
    appt = db.session.get(Appointment, appointment_id)
    if appt is None or appt.doctor_id != doctor.id:  # doctors only touch their own appointments
        abort(404)
    note = clean(request.form.get("note"), 500) or None
    when = f"{appt.appt_date:%d %b %Y} at {appt.start_time:%I:%M %p}"
    if action == "accept" and appt.status == "pending":
        appt.status, msg = "confirmed", f"{doctor.name} confirmed your appointment on {when}."
    elif action == "reject" and appt.status in ("pending", "confirmed"):
        appts.release(appt, "rejected")
        msg = f"{doctor.name} could not accept your appointment on {when}."
    elif action == "complete" and appt.status == "confirmed" and appts.is_past(appt):
        appt.status, msg = "completed", f"Your appointment with {doctor.name} on {when} was marked completed."
    else:
        flash("That action is not available for this appointment.", "warning")
        return redirect(url_for("doctor_portal.index"))
    if note:
        appt.doctor_note = note
    p = appt.patient.ensure_related()
    if p.profile.notify_appointments:
        notify(appt.patient_id, f"Appointment {appt.status}", msg,
               link=url_for("appointments.detail", appointment_id=appt.id), category="appointment")
    audit(f"appointment.{action}", "Appointment", appt.id)
    db.session.commit()
    flash(f"Appointment {appt.status}.", "success")
    return redirect(url_for("doctor_portal.index"))


@bp.route("/availability/add", methods=["POST"])
@doctor_required
def add_availability():
    doctor = _me()
    weekday = request.form.get("weekday", type=int)
    start, end = parse_time(request.form.get("start_time")), parse_time(request.form.get("end_time"))
    minutes = request.form.get("slot_minutes", type=int)
    if weekday is None or not 0 <= weekday <= 6 or start is None or end is None or minutes not in (15, 20, 30, 45, 60):
        flash("Please fill in a valid day, start time, end time and slot length.", "danger")
    elif end <= start:
        flash("End time must be after the start time.", "danger")
    elif any(b.weekday == weekday and b.start_time < end and start < b.end_time for b in doctor.availability):
        flash("That time overlaps one of your existing availability blocks.", "danger")
    else:
        db.session.add(DoctorAvailability(doctor_id=doctor.id, weekday=weekday, start_time=start, end_time=end, slot_minutes=minutes))
        try:
            audit("availability.add", "Doctor", doctor.id)
            db.session.commit()
            flash("Availability added.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("That availability block already exists.", "danger")
    return redirect(url_for("doctor_portal.index") + "#availability")


@bp.route("/availability/<int:block_id>/<action>", methods=["POST"])
@doctor_required
def change_availability(block_id, action):
    doctor = _me()
    block = db.session.get(DoctorAvailability, block_id)
    if block is None or block.doctor_id != doctor.id:
        abort(404)
    if action == "delete":
        db.session.delete(block)
    elif action == "toggle":
        block.is_active = not block.is_active
    else:
        abort(404)
    audit(f"availability.{action}", "Doctor", doctor.id)
    db.session.commit()
    flash("Availability updated. Existing bookings are not affected.", "success")
    return redirect(url_for("doctor_portal.index") + "#availability")


@bp.route("/profile", methods=["POST"])
@doctor_required
def update_profile():
    doctor = _me()
    fee, fee_err = parse_number(request.form.get("consultation_fee"), 0, 1000000)
    exp, exp_err = parse_number(request.form.get("experience_years"), 0, 80, integer=True)
    if fee_err or exp_err or fee is None or exp is None:
        flash("Please enter a valid fee and years of experience.", "danger")
    else:
        doctor.consultation_fee, doctor.experience_years = fee, exp
        doctor.qualifications = clean(request.form.get("qualifications"), 255) or None
        doctor.location = clean(request.form.get("location"), 200) or None
        doctor.bio = clean(request.form.get("bio"), 2000) or None
        audit("doctor.update_profile", "Doctor", doctor.id)
        db.session.commit()
        flash("Professional profile updated.", "success")
    return redirect(url_for("doctor_portal.index") + "#profile")
