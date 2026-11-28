from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db, limiter
from ..models import Appointment
from ..services import appointment_service as appts
from ..services.audit_service import audit, notify
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned
from ..utils.validators import clean, parse_date, parse_time

bp = Blueprint("appointments", __name__, url_prefix="/appointments")


@bp.route("/")
@patient_required
def index():
    all_appts = Appointment.query.filter_by(patient_id=current_user.id) \
        .order_by(Appointment.appt_date.desc(), Appointment.start_time.desc()).all()
    upcoming = sorted([a for a in all_appts if a.is_active and not appts.is_past(a)],
                      key=lambda a: (a.appt_date, a.start_time))
    past = [a for a in all_appts if a not in upcoming]
    return render_template("appointments/index.html", upcoming=upcoming, past=past)


@bp.route("/book", methods=["POST"])
@patient_required
@limiter.limit("20 per hour")
def book():
    doctor_id = request.form.get("doctor_id", type=int)
    day, slot = parse_date(request.form.get("date")), parse_time(request.form.get("time"))
    try:
        appt = appts.book(current_user.id, doctor_id, day, slot, clean(request.form.get("reason"), 500))
    except appts.BookingError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("doctors.detail", doctor_id=doctor_id) if doctor_id else url_for("doctors.index"))
    notify(appt.doctor.user_id, "New appointment request",
           f"{current_user.full_name} requested {appt.appt_date:%d %b %Y} at {appt.start_time:%I:%M %p}.",
           link=url_for("doctor_portal.index"), category="appointment")
    audit("appointment.book", "Appointment", appt.id)
    db.session.commit()
    flash("Your appointment request has been booked.", "success")
    return redirect(url_for("appointments.detail", appointment_id=appt.id, booked=1))


@bp.route("/<int:appointment_id>")
@patient_required
def detail(appointment_id):
    appt = get_owned(Appointment, appointment_id, "patient_id")
    return render_template("appointments/detail.html", a=appt, is_past=appts.is_past(appt),
                           dates=appts.available_dates(appt.doctor) if appt.is_active else [],
                           just_booked=bool(request.args.get("booked")))


@bp.route("/<int:appointment_id>/cancel", methods=["POST"])
@patient_required
def cancel(appointment_id):
    appt = get_owned(Appointment, appointment_id, "patient_id")
    if not appt.is_active or appts.is_past(appt):
        flash("This appointment can no longer be cancelled.", "warning")
    else:
        appts.release(appt, "cancelled")
        notify(appt.doctor.user_id, "Appointment cancelled",
               f"{current_user.full_name} cancelled {appt.appt_date:%d %b %Y} at {appt.start_time:%I:%M %p}.",
               link=url_for("doctor_portal.index"), category="appointment")
        audit("appointment.cancel", "Appointment", appt.id)
        db.session.commit()
        flash("Appointment cancelled.", "info")
    return redirect(url_for("appointments.detail", appointment_id=appt.id))


@bp.route("/<int:appointment_id>/reschedule", methods=["POST"])
@patient_required
@limiter.limit("20 per hour")
def reschedule(appointment_id):
    appt = get_owned(Appointment, appointment_id, "patient_id")
    day, slot = parse_date(request.form.get("date")), parse_time(request.form.get("time"))
    try:
        appts.reschedule(appt, day, slot)
    except appts.BookingError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("appointments.detail", appointment_id=appointment_id))
    notify(appt.doctor.user_id, "Appointment rescheduled",
           f"{current_user.full_name} moved their appointment to {appt.appt_date:%d %b %Y} at {appt.start_time:%I:%M %p}.",
           link=url_for("doctor_portal.index"), category="appointment")
    audit("appointment.reschedule", "Appointment", appt.id)
    db.session.commit()
    flash("Appointment rescheduled. The doctor will confirm the new time.", "success")
    return redirect(url_for("appointments.detail", appointment_id=appt.id))
