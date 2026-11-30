from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (APPOINTMENT_STATUSES, EMERGENCY_STATUSES, Appointment, AuditLog, Doctor, EmergencyRequest,
                      MedicalReport, Specialization, User, HospitalProfile)
from ..services import appointment_service as appts
from ..services.audit_service import audit, notify
from ..utils.decorators import admin_required
from ..utils.validators import clean, parse_number, password_problems, valid_email, valid_phone

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/")
@admin_required
def index():
    stats = {"users": User.query.count(), "patients": User.query.filter_by(role="patient").count(),
             "doctors": Doctor.query.count(), "hospitals": User.query.filter_by(role="hospital").count(), "appointments": Appointment.query.count(),
             "reports": MedicalReport.query.count(), "emergencies": EmergencyRequest.query.count(),
             "open_emergencies": EmergencyRequest.query.filter(EmergencyRequest.status.in_(("open", "acknowledged", "in_progress"))).count()}
    return render_template("admin/dashboard.html", stats=stats,
                           emergencies=EmergencyRequest.query.order_by(EmergencyRequest.created_at.desc()).limit(5).all(),
                           activity=AuditLog.query.order_by(AuditLog.created_at.desc()).limit(12).all())


# ----------------------------------------------------------------- users
@bp.route("/users")
@admin_required
def users():
    q, role = clean(request.args.get("q"), 80), request.args.get("role", "")
    query = User.query
    if q:
        query = query.filter(db.or_(User.full_name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    if role in ("patient", "doctor", "hospital", "admin"):
        query = query.filter_by(role=role)
    return render_template("admin/users.html", users=query.order_by(User.created_at.desc()).limit(300).all(), q=q, role=role)


@bp.route("/users/<int:user_id>/<action>", methods=["POST"])
@admin_required
def user_action(user_id, action):
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash("You cannot change your own account here.", "warning")
    elif action == "toggle":
        user.is_active = not user.is_active
        audit("admin.user_" + ("activate" if user.is_active else "deactivate"), "User", user.id)
        db.session.commit()
        flash(f"{user.full_name} is now {'active' if user.is_active else 'deactivated'}.", "success")
    elif action == "make-admin" and user.role == "patient":
        user.role = "admin"
        audit("admin.user_promote", "User", user.id)
        db.session.commit()
        flash(f"{user.full_name} is now an administrator.", "success")
    elif action == "make-patient" and user.role == "admin":
        user.role = "patient"
        audit("admin.user_demote", "User", user.id)
        db.session.commit()
        flash(f"{user.full_name} is now a patient account.", "success")
    else:
        abort(400)
    return redirect(url_for("admin.users"))


# ----------------------------------------------------------------- hospitals
@bp.route("/hospitals")
@admin_required
def hospitals():
    accounts = User.query.filter_by(role="hospital").order_by(User.full_name).all()
    return render_template("admin/hospitals.html", hospitals=accounts)


def _location_from_form(f, profile, address, name, errors):
    """Apply the location part of the hospital form. Manual coordinates win; otherwise the address is
    looked up when it changed or no position is known yet."""
    from ..services import hospital_locator as loc
    lat_raw, lon_raw = (f.get("latitude") or "").strip(), (f.get("longitude") or "").strip()
    if lat_raw or lon_raw:
        lat, lat_err = parse_number(lat_raw, -90, 90)
        lon, lon_err = parse_number(lon_raw, -180, 180)
        if lat_err or lon_err or lat is None or lon is None or not loc.valid_coordinates(lat, lon):
            errors["location"] = "Enter both latitude and longitude as decimal degrees, e.g. 15.418347 and 75.048771."
            return None
        unchanged = profile.has_location and abs(float(profile.latitude) - lat) < 1e-6 and abs(float(profile.longitude) - lon) < 1e-6
        if not unchanged:
            loc.set_location(profile, lat, lon, "Entered by an administrator", "manual")
        return "kept" if unchanged else "manual"
    if f.get("lookup") or not profile.has_location or profile.address != address:
        hit = loc.geocode(address, name)
        if hit:
            loc.set_location(profile, hit["lat"], hit["lon"], hit["label"], "geocoded")
            return "geocoded"
        loc.set_location(profile)
        return "not_found"
    return "kept"


def _hospital_form(user=None):
    existing = user          # None when adding a hospital
    errors = {}
    profile = user.hospital_profile if user else None
    form = request.form if request.method == "POST" else ({
        "hospital_name": profile.hospital_name if profile else "", "contact_name": user.full_name,
        "email": user.email, "phone": user.phone, "address": profile.address if profile else "",
        "latitude": f"{float(profile.latitude):.6f}" if profile and profile.has_location else "",
        "longitude": f"{float(profile.longitude):.6f}" if profile and profile.has_location else ""} if user else {})
    if request.method == "POST":
        name = clean(request.form.get("hospital_name"), 160)
        contact = clean(request.form.get("contact_name"), 120)
        email = valid_email(clean(request.form.get("email"), 190)) if user is None else user.email
        phone = clean(request.form.get("phone"), 20)
        address = clean(request.form.get("address"), 400)
        password = request.form.get("password", "")
        if len(name) < 2: errors["hospital_name"] = "Enter the hospital name."
        if len(contact) < 2: errors["contact_name"] = "Enter a contact person's name."
        if user is None:
            if not email: errors["email"] = "Enter a valid email address."
            elif User.query.filter_by(email=email).first(): errors["email"] = "This email is already registered."
            problems = password_problems(password)
            if problems: errors["password"] = "Password needs " + ", ".join(problems) + "."
        if not valid_phone(phone): errors["phone"] = "Enter a valid contact number."
        if len(address) < 5: errors["address"] = "Enter the hospital address."
        if not errors:
            if user is None:
                user = User(full_name=contact, email=email, phone=phone, role="hospital", is_active=True)
                user.set_password(password)
                user.ensure_related()
                user.hospital_profile = HospitalProfile(hospital_name=name, address="")
                db.session.add(user)
            profile = user.hospital_profile or HospitalProfile(hospital_name=name, address=address)
            user.hospital_profile = profile
            outcome = _location_from_form(request.form, profile, address, name, errors)
            if not errors:
                user.full_name, user.phone = contact, phone
                profile.hospital_name, profile.address = name, address
                try:
                    db.session.flush()
                    audit("admin.hospital_save", "User", user.id, f"location={outcome}")
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    errors["email"] = "This email is already registered."
                else:
                    if outcome == "not_found":
                        flash("Hospital saved, but its address could not be found on the map. Enter its latitude and "
                              "longitude so SOS requests can be routed to it by distance - until then it is alerted last.",
                              "warning")
                    elif outcome in ("geocoded", "manual"):
                        flash("Hospital saved with its map location. Check that the location shown is correct.", "success")
                    else:
                        flash("Hospital saved.", "success")
                    return redirect(url_for("admin.hospital_edit", user_id=user.id))
            db.session.rollback()
    return render_template("admin/hospital_form.html", errors=errors, form=form, hospital=existing,
                           profile=existing.hospital_profile if existing else None), (400 if errors else 200)


@bp.route("/hospitals/new", methods=["GET", "POST"])
@admin_required
def hospital_new():
    return _hospital_form()


@bp.route("/hospitals/<int:user_id>", methods=["GET", "POST"])
@admin_required
def hospital_edit(user_id):
    user = db.session.get(User, user_id)
    if user is None or user.role != "hospital":
        abort(404)
    return _hospital_form(user)


# ----------------------------------------------------------------- doctors
@bp.route("/doctors")
@admin_required
def doctors():
    return render_template("admin/doctors.html", doctors=Doctor.query.join(User, Doctor.user_id == User.id).order_by(User.full_name).all())


@bp.route("/doctors/new", methods=["GET", "POST"])
@bp.route("/doctors/<int:doctor_id>/edit", methods=["GET", "POST"])
@admin_required
def doctor_form(doctor_id=None):
    doctor = (db.session.get(Doctor, doctor_id) or abort(404)) if doctor_id else None
    errors = {}
    if request.method == "POST":
        f = request.form
        name, phone = clean(f.get("full_name"), 120), clean(f.get("phone"), 20)
        fee, fee_err = parse_number(f.get("consultation_fee"), 0, 1000000)
        exp, exp_err = parse_number(f.get("experience_years"), 0, 80, integer=True)
        spec = db.session.get(Specialization, f.get("specialization_id", type=int) or 0)
        if len(name) < 2:
            errors["full_name"] = "Name is required."
        if not valid_phone(phone):
            errors["phone"] = "Valid phone number required."
        if fee is None or fee_err:
            errors["consultation_fee"] = "Enter a valid fee."
        if exp is None or exp_err:
            errors["experience_years"] = "Enter valid years of experience."
        if spec is None:
            errors["specialization_id"] = "Choose a specialization."
        email = None
        if doctor is None:
            email = valid_email(clean(f.get("email"), 190))
            if not email:
                errors["email"] = "Valid email required."
            elif User.query.filter_by(email=email).first():
                errors["email"] = "This email is already registered."
            problems = password_problems(f.get("password", ""))
            if problems:
                errors["password"] = "Password needs " + ", ".join(problems) + "."
        if not errors:
            if doctor is None:
                user = User(full_name=name, email=email, phone=phone, role="doctor")
                user.set_password(f.get("password"))
                user.ensure_related()
                doctor = Doctor(user=user)
                db.session.add(user)
            doctor.user.full_name, doctor.user.phone = name, phone
            doctor.specialization = spec
            doctor.consultation_fee, doctor.experience_years = fee, exp
            doctor.qualifications = clean(f.get("qualifications"), 255) or None
            doctor.location = clean(f.get("location"), 200) or None
            doctor.bio = clean(f.get("bio"), 2000) or None
            doctor.is_listed = bool(f.get("is_listed"))
            try:
                db.session.flush()
                audit("admin.doctor_save", "Doctor", doctor.id)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                errors["email"] = "This email is already registered."
            else:
                flash("Doctor record saved.", "success")
                return redirect(url_for("admin.doctors"))
    return render_template("admin/doctor_form.html", doctor=doctor, errors=errors, form=request.form,
                           specializations=Specialization.query.order_by(Specialization.name).all()), (400 if errors else 200)


# ----------------------------------------------------------------- specializations
@bp.route("/specializations", methods=["GET", "POST"])
@admin_required
def specializations():
    if request.method == "POST":
        action, sid = request.form.get("_action"), request.form.get("id", type=int)
        name, desc = clean(request.form.get("name"), 100), clean(request.form.get("description"), 300) or None
        spec = db.session.get(Specialization, sid) if sid else None
        try:
            if action == "delete" and spec:
                if spec.doctors:
                    flash("Reassign the doctors in this specialization before deleting it.", "warning")
                else:
                    db.session.delete(spec)
                    audit("admin.specialization_delete", "Specialization", sid)
                    db.session.commit()
                    flash("Specialization deleted.", "info")
            elif not name:
                flash("Name is required.", "danger")
            else:
                if spec is None:
                    spec = Specialization()
                    db.session.add(spec)
                spec.name, spec.description = name, desc
                db.session.flush()
                audit("admin.specialization_save", "Specialization", spec.id)
                db.session.commit()
                flash("Specialization saved.", "success")
        except IntegrityError:
            db.session.rollback()
            flash("A specialization with that name already exists.", "danger")
        return redirect(url_for("admin.specializations"))
    return render_template("admin/specializations.html", items=Specialization.query.order_by(Specialization.name).all())


# ----------------------------------------------------------------- appointments
@bp.route("/appointments")
@admin_required
def appointments():
    status = request.args.get("status", "")
    query = Appointment.query
    if status in APPOINTMENT_STATUSES:
        query = query.filter_by(status=status)
    return render_template("admin/appointments.html", status=status, statuses=APPOINTMENT_STATUSES,
                           items=query.order_by(Appointment.appt_date.desc(), Appointment.start_time.desc()).limit(300).all())


@bp.route("/appointments/<int:appointment_id>/status", methods=["POST"])
@admin_required
def appointment_status(appointment_id):
    appt = db.session.get(Appointment, appointment_id) or abort(404)
    new = request.form.get("status")
    if new == "cancelled" and appt.is_active:
        appts.release(appt, "cancelled")
    elif new == "confirmed" and appt.status == "pending":
        appt.status = "confirmed"
    elif new == "completed" and appt.status == "confirmed":
        appt.status = "completed"
    else:
        flash("That status change is not allowed.", "warning")
        return redirect(url_for("admin.appointments"))
    notify(appt.patient_id, f"Appointment {appt.status}",
           f"An administrator marked your appointment on {appt.appt_date:%d %b %Y} as {appt.status}.",
           link=url_for("appointments.detail", appointment_id=appt.id), category="appointment")
    audit("admin.appointment_status", "Appointment", appt.id, f"status={appt.status}")
    db.session.commit()
    flash("Appointment updated.", "success")
    return redirect(url_for("admin.appointments"))


# ----------------------------------------------------------------- emergencies
@bp.route("/emergencies")
@admin_required
def emergencies():
    from ..services import emergency_service
    emergency_service.refresh_open_requests()
    status = request.args.get("status", "")
    query = EmergencyRequest.query
    if status in EMERGENCY_STATUSES:
        query = query.filter_by(status=status)
    audit("admin.view_emergencies", commit=True)
    return render_template("admin/emergencies.html", status=status, statuses=EMERGENCY_STATUSES,
                           items=query.order_by(EmergencyRequest.created_at.desc()).limit(200).all())


@bp.route("/emergencies/<int:request_id>", methods=["POST"])
@admin_required
def emergency_update(request_id):
    req = db.session.get(EmergencyRequest, request_id) or abort(404)
    new = request.form.get("status")
    if new not in EMERGENCY_STATUSES:
        abort(400)
    req.status = new
    req.admin_note = clean(request.form.get("admin_note"), 500) or None
    req.handled_by_id = current_user.id
    notify(req.user_id, "Emergency request updated", f"Status: {new.replace('_', ' ').title()}",
           link=url_for("emergency.detail", request_id=req.id), category="emergency")
    audit("admin.emergency_status", "EmergencyRequest", req.id, f"status={new}")
    db.session.commit()
    flash("Emergency request updated.", "success")
    return redirect(url_for("admin.emergencies") + f"#req-{req.id}")


@bp.route("/activity")
@admin_required
def activity():
    page = max(request.args.get("page", 1, type=int), 1)
    action = clean(request.args.get("action"), 60)
    query = AuditLog.query
    if action:
        query = query.filter(AuditLog.action.like(f"{action}%"))
    logs = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).offset((page - 1) * 50).limit(51).all()
    return render_template("admin/activity.html", logs=logs[:50], page=page, has_next=len(logs) > 50, action=action)
