from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import login_required

from ..extensions import db
from ..models import WEEKDAYS, Doctor, DoctorAvailability, Specialization, User
from ..services import appointment_service as appts
from ..utils.validators import clean, parse_date, parse_number

bp = Blueprint("doctors", __name__, url_prefix="/doctors")


def listed_doctor_or_404(doctor_id):
    doctor = db.session.get(Doctor, doctor_id)
    if doctor is None or not doctor.is_listed or not doctor.user.is_active:
        abort(404)
    return doctor


@bp.route("/")
@login_required
def index():
    q = clean(request.args.get("q"), 80)
    spec = request.args.get("specialization", type=int)
    day = request.args.get("day", type=int)
    max_fee, _ = parse_number(request.args.get("max_fee"), 0, 1000000)
    query = Doctor.query.join(User, Doctor.user_id == User.id).outerjoin(Specialization) \
        .filter(Doctor.is_listed.is_(True), User.is_active.is_(True))
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(User.full_name.ilike(like), Specialization.name.ilike(like), Doctor.location.ilike(like)))
    if spec:
        query = query.filter(Doctor.specialization_id == spec)
    if max_fee is not None:
        query = query.filter(Doctor.consultation_fee <= max_fee)
    if day is not None and 0 <= day <= 6:
        query = query.filter(Doctor.availability.any(db.and_(DoctorAvailability.weekday == day,
                                                             DoctorAvailability.is_active.is_(True))))
    doctors = query.order_by(User.full_name).all()
    return render_template("doctors/index.html", doctors=doctors, weekdays=WEEKDAYS,
                           specializations=Specialization.query.order_by(Specialization.name).all(),
                           f={"q": q, "specialization": spec, "day": day, "max_fee": request.args.get("max_fee", "")})


@bp.route("/<int:doctor_id>")
@login_required
def detail(doctor_id):
    doctor = listed_doctor_or_404(doctor_id)
    return render_template("doctors/detail.html", doctor=doctor, dates=appts.available_dates(doctor),
                           reschedule_id=request.args.get("reschedule", type=int))


@bp.route("/<int:doctor_id>/api/slots")
@login_required
def slots(doctor_id):
    doctor = listed_doctor_or_404(doctor_id)
    day = parse_date(request.args.get("date"))
    if day is None:
        return jsonify(ok=False, error="Invalid date."), 400
    return jsonify(ok=True, date=day.isoformat(),
                   slots=[{"value": s.strftime("%H:%M"), "label": s.strftime("%I:%M %p").lstrip("0")}
                          for s in appts.available_slots(doctor, day)])
