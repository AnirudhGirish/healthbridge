"""Slot generation and race-safe booking."""
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import ACTIVE_APPOINTMENT_STATUSES, Appointment, Doctor
from ..utils.timeutil import local_now, local_today


class BookingError(Exception):
    pass


def booking_window():
    days = current_app.config["APPOINTMENT_BOOKING_WINDOW_DAYS"]
    return local_today(), local_today() + timedelta(days=days)


def generate_slots(doctor, day):
    """All slot start times the doctor offers on `day` (ignores bookings)."""
    slots = []
    for block in doctor.availability:
        if not block.is_active or block.weekday != day.weekday():
            continue
        cur = datetime.combine(day, block.start_time)
        end = datetime.combine(day, block.end_time)
        step = timedelta(minutes=block.slot_minutes)
        while cur + step <= end:
            slots.append(cur.time())
            cur += step
    return sorted(set(slots))


def available_slots(doctor, day):
    """Slots that are offered, in the future, and not already held by an active booking."""
    start, end = booking_window()
    if not (start <= day <= end) or not doctor.is_listed or not doctor.user.is_active:
        return []
    taken = {a.start_time for a in Appointment.query.filter(
        Appointment.doctor_id == doctor.id, Appointment.appt_date == day,
        Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES))}
    now = local_now()
    return [s for s in generate_slots(doctor, day)
            if s not in taken and datetime.combine(day, s) > now + timedelta(minutes=15)]


def available_dates(doctor):
    start, end = booking_window()
    days, d = [], start
    weekdays = set(doctor.available_weekdays)
    while d <= end:
        if d.weekday() in weekdays:
            days.append(d)
        d += timedelta(days=1)
    return days


def _check_slot(doctor, patient_id, day, slot, ignore_appointment_id=None):
    if doctor is None or not doctor.is_listed or not doctor.user.is_active:
        raise BookingError("This doctor is not accepting appointments.")
    if day is None or slot is None:
        raise BookingError("Please choose a valid date and time.")
    if slot not in available_slots(doctor, day):
        raise BookingError("That time slot is not available. Please choose another one.")
    q = Appointment.query.filter(Appointment.patient_id == patient_id, Appointment.appt_date == day,
                                 Appointment.start_time == slot,
                                 Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES))
    if ignore_appointment_id:
        q = q.filter(Appointment.id != ignore_appointment_id)
    if q.first():
        raise BookingError("You already have another appointment at that time.")


def book(patient_id, doctor_id, day, slot, reason=None):
    """Create an appointment. The UNIQUE slot_key index is the final arbiter, so two
    simultaneous requests for the same slot can never both succeed."""
    doctor = db.session.get(Doctor, doctor_id)
    _check_slot(doctor, patient_id, day, slot)
    appt = Appointment(patient_id=patient_id, doctor_id=doctor.id, appt_date=day, start_time=slot,
                       status="pending", reason=(reason or "")[:500] or None,
                       slot_key=Appointment.make_slot_key(doctor.id, day, slot))
    db.session.add(appt)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise BookingError("Sorry, that slot was just booked by someone else. Please pick another time.")
    return appt


def reschedule(appt, day, slot):
    if not appt.is_active:
        raise BookingError("Only pending or confirmed appointments can be rescheduled.")
    _check_slot(appt.doctor, appt.patient_id, day, slot, ignore_appointment_id=appt.id)
    appt.appt_date, appt.start_time = day, slot
    appt.slot_key = Appointment.make_slot_key(appt.doctor_id, day, slot)
    appt.status = "pending"  # the doctor confirms the new time
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise BookingError("Sorry, that slot was just booked by someone else. Please pick another time.")
    return appt


def release(appt, new_status):
    """Cancel / reject: free the slot so it can be booked again."""
    appt.status = new_status
    appt.slot_key = None


def is_past(appt):
    return datetime.combine(appt.appt_date, appt.start_time) < local_now()
