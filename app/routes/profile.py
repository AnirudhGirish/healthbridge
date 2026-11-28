from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import BLOOD_GROUPS
from ..services.audit_service import audit
from ..utils.validators import clean, parse_date, valid_dob, valid_phone

bp = Blueprint("profile", __name__)
GENDERS = ("", "Female", "Male", "Non-binary", "Other", "Prefer not to say")


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def index():
    user = current_user.ensure_related()
    errors = {}
    if request.method == "POST":
        f = request.form
        name, phone = clean(f.get("full_name"), 120), clean(f.get("phone"), 20)
        dob = parse_date(f.get("date_of_birth"))
        gender, blood = clean(f.get("gender"), 30), clean(f.get("blood_group"), 5)
        ec_phone = clean(f.get("ec_phone"), 20)
        if len(name) < 2:
            errors["full_name"] = "Please enter your full name."
        if not valid_phone(phone):
            errors["phone"] = "Please enter a valid phone number."
        if not valid_dob(dob):
            errors["date_of_birth"] = "Please enter a valid date of birth."
        if gender not in GENDERS:
            errors["gender"] = "Please choose one of the listed options."
        if blood and blood not in BLOOD_GROUPS:
            errors["blood_group"] = "Please choose a valid blood group."
        if ec_phone and not valid_phone(ec_phone):
            errors["ec_phone"] = "Please enter a valid emergency contact number."
        if not errors:
            user.full_name, user.phone, user.date_of_birth = name, phone, dob
            user.profile.gender = gender or None
            user.profile.address = clean(f.get("address"), 400) or None
            mb = user.medical_background
            mb.blood_group = blood or None
            mb.conditions = clean(f.get("conditions"), 2000) or None
            mb.allergies = clean(f.get("allergies"), 2000) or None
            mb.current_medications = clean(f.get("current_medications"), 2000) or None
            mb.medical_history = clean(f.get("medical_history"), 4000) or None
            ec = user.emergency_contact
            ec.name = clean(f.get("ec_name"), 120) or None
            ec.phone = ec_phone or None
            ec.relationship = clean(f.get("ec_relationship"), 60) or None
            audit("profile.update", "User", user.id)
            db.session.commit()
            flash("Your profile has been saved.", "success")
            return redirect(url_for("profile.index"))
        db.session.rollback()
        flash("Please correct the highlighted fields.", "danger")
    db.session.commit()  # persist lazily created 1:1 rows
    return render_template("profile.html", user=user, errors=errors, genders=GENDERS, blood_groups=BLOOD_GROUPS,
                           form=request.form if errors else None, completion=user.profile_completion()), (400 if errors else 200)
