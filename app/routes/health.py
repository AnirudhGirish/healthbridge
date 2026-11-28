from datetime import datetime, time, timedelta

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import HealthMeasurement
from ..services.audit_service import audit
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned, local_now
from ..utils.validators import clean, parse_date, parse_datetime, parse_number

bp = Blueprint("health", __name__, url_prefix="/health")


def _fill(m, form):
    errors = []
    when = parse_datetime(form.get("measured_at"))
    if when is None:
        errors.append("Please enter a valid date and time.")
    elif when > local_now() + timedelta(minutes=5):
        errors.append("Date and time cannot be in the future.")
    values = {}
    for field, label, lo, hi, integer in (("systolic", "Systolic pressure", 50, 300, True),
                                          ("diastolic", "Diastolic pressure", 30, 200, True),
                                          ("glucose", "Blood glucose", 10, 1000, False),
                                          ("weight", "Weight", 1, 500, False),
                                          ("heart_rate", "Heart rate", 20, 300, True)):
        values[field], err = parse_number(form.get(field), lo, hi, integer)
        if err:
            errors.append(f"{label} {err}.")
    if (values["systolic"] is None) != (values["diastolic"] is None):
        errors.append("Enter both systolic and diastolic blood pressure.")
    elif values["systolic"] is not None and values["systolic"] <= values["diastolic"]:
        errors.append("Systolic pressure must be higher than diastolic pressure.")
    if all(v is None for v in values.values()) and not errors:
        errors.append("Enter at least one measurement.")
    if not errors:
        m.measured_at = when
        for k, v in values.items():
            setattr(m, k, v)
        m.notes = clean(form.get("notes"), 500) or None
    return errors


def _query():
    q = HealthMeasurement.query.filter_by(user_id=current_user.id)
    start, end = parse_date(request.args.get("from")), parse_date(request.args.get("to"))
    if start:
        q = q.filter(HealthMeasurement.measured_at >= datetime.combine(start, time.min))
    if end:
        q = q.filter(HealthMeasurement.measured_at <= datetime.combine(end, time.max))
    return q, start, end


@bp.route("/")
@patient_required
def index():
    q, start, end = _query()
    items = q.order_by(HealthMeasurement.measured_at.desc()).all()
    return render_template("health.html", items=items, start=start, end=end,
                           now_value=local_now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/api/data")
@patient_required
def data():
    """Chart data: only the logged-in user's stored measurements."""
    q, _, _ = _query()
    rows = q.order_by(HealthMeasurement.measured_at).all()
    f = lambda v: float(v) if v is not None else None  # noqa: E731
    return jsonify(ok=True, count=len(rows), points=[
        {"t": r.measured_at.strftime("%Y-%m-%dT%H:%M"), "label": r.measured_at.strftime("%d %b %H:%M"),
         "systolic": r.systolic, "diastolic": r.diastolic, "glucose": f(r.glucose), "weight": f(r.weight),
         "heart_rate": r.heart_rate} for r in rows])


@bp.route("/add", methods=["POST"])
@patient_required
def add():
    m = HealthMeasurement(user_id=current_user.id)
    errors = _fill(m, request.form)
    if errors:
        flash(" ".join(errors), "danger")
    else:
        db.session.add(m)
        db.session.flush()
        audit("health.add", "HealthMeasurement", m.id)
        db.session.commit()
        flash("Measurement saved.", "success")
    return redirect(url_for("health.index"))


@bp.route("/<int:measurement_id>/edit", methods=["POST"])
@patient_required
def edit(measurement_id):
    m = get_owned(HealthMeasurement, measurement_id)
    errors = _fill(m, request.form)
    if errors:
        db.session.rollback()
        flash(" ".join(errors), "danger")
    else:
        audit("health.edit", "HealthMeasurement", m.id)
        db.session.commit()
        flash("Measurement updated.", "success")
    return redirect(url_for("health.index"))


@bp.route("/<int:measurement_id>/delete", methods=["POST"])
@patient_required
def delete(measurement_id):
    m = get_owned(HealthMeasurement, measurement_id)
    db.session.delete(m)
    audit("health.delete", "HealthMeasurement", measurement_id)
    db.session.commit()
    flash("Measurement deleted.", "info")
    return redirect(url_for("health.index"))
