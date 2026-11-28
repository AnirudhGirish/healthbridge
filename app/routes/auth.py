from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError

from ..extensions import db, limiter
from ..models import User, utcnow
from ..services.audit_service import audit
from ..services.mail_service import mail_configured, send_mail
from ..utils.validators import (clean, parse_date, password_problems, safe_next, valid_dob, valid_email,
                                valid_phone)
from .main import home_url

bp = Blueprint("auth", __name__)
# A valid hash to compare against when the e-mail is unknown, so timing does not reveal which e-mails exist.
_DUMMY_HASH = None


def _age(dob):
    from datetime import date
    t = date.today()
    return t.year - dob.year - ((t.month, t.day) < (dob.month, dob.day))


def _serializer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-reset")


@bp.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def register():
    if current_user.is_authenticated:
        return redirect(home_url(current_user))
    form, errors = {}, {}
    if request.method == "POST":
        form = {k: clean(request.form.get(k), 190) for k in ("full_name", "email", "phone", "date_of_birth")}
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if len(form["full_name"]) < 2 or len(form["full_name"]) > 120:
            errors["full_name"] = "Please enter your full name."
        email = valid_email(form["email"])
        if not email:
            errors["email"] = "Please enter a valid email address."
        elif User.query.filter_by(email=email).first():
            errors["email"] = "An account with this email already exists. Please log in instead."
        if not valid_phone(form["phone"]):
            errors["phone"] = "Please enter a valid phone number (digits, optional + and spaces)."
        dob = parse_date(form["date_of_birth"])
        if not valid_dob(dob):
            errors["date_of_birth"] = "Please enter a valid date of birth."
        elif _age(dob) < 18:
            errors["date_of_birth"] = "You must be 18 or older to create an account. A parent or guardian can keep records for you."
        form["accept_terms"] = bool(request.form.get("accept_terms"))
        form["consent_health"] = bool(request.form.get("consent_health"))
        if not form["accept_terms"]:
            errors["accept_terms"] = "Please agree to the Terms of Service and Privacy Policy to continue."
        if not form["consent_health"]:
            errors["consent_health"] = "HealthBridge needs your consent to store your health information."
        problems = password_problems(password)
        if problems:
            errors["password"] = "Password needs " + ", ".join(problems) + "."
        if password != confirm:
            errors["confirm_password"] = "Passwords do not match."
        if not errors:
            now = utcnow()
            user = User(full_name=form["full_name"], email=email, phone=form["phone"], date_of_birth=dob, role="patient",
                        terms_accepted_at=now, terms_version=current_app.config["TERMS_VERSION"], health_consent_at=now)
            user.set_password(password)
            user.ensure_related()
            db.session.add(user)
            try:
                db.session.flush()
                audit("auth.register", "User", user.id, user_id=user.id)
                db.session.commit()
            except IntegrityError:  # unique index caught a simultaneous duplicate
                db.session.rollback()
                errors["email"] = "An account with this email already exists. Please log in instead."
            else:
                flash("Your account has been created. Please log in.", "success")
                return redirect(url_for("auth.login"))
    return render_template("auth/register.html", form=form, errors=errors), (400 if errors else 200)


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute; 50 per hour", methods=["POST"])
def login():
    global _DUMMY_HASH
    if current_user.is_authenticated:
        return redirect(home_url(current_user))
    email_in = ""
    if request.method == "POST":
        email_in = clean(request.form.get("email"), 190).lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email_in).first()
        ok = False
        if user:
            ok = user.check_password(password)
        else:
            if _DUMMY_HASH is None:
                dummy = User()
                dummy.set_password("not-a-real-password")
                _DUMMY_HASH = dummy
            _DUMMY_HASH.check_password(password)
        if ok and not user.is_active:
            flash("This account has been deactivated. Please contact the administrator.", "danger")
        elif ok:
            login_user(user, remember=bool(request.form.get("remember")))
            user.last_login_at = utcnow()
            audit("auth.login", "User", user.id, user_id=user.id)
            db.session.commit()
            return redirect(safe_next(request.args.get("next")) or home_url(user))
        else:
            audit("auth.login_failed", "User", user.id if user else None, user_id=user.id if user else None, commit=True)
            flash("Incorrect email or password.", "danger")
        return render_template("auth/login.html", email=email_in), 401
    return render_template("auth/login.html", email=email_in)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    audit("auth.logout", "User", current_user.id, commit=True)
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("main.index"))


@bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    """Only functional when an e-mail service is configured (MAIL_* settings)."""
    if request.method == "POST" and mail_configured():
        email = clean(request.form.get("email"), 190).lower()
        user = User.query.filter_by(email=email, is_active=True).first()
        if user:
            # the token is bound to the current password hash, so it stops working once used
            token = _serializer().dumps({"id": user.id, "h": user.password_hash[-12:]})
            link = url_for("auth.reset_password", token=token, _external=True)
            send_mail(user.email, "Reset your HealthBridge password",
                      f"Hello {user.full_name},\n\nUse this link within 30 minutes to choose a new password:\n{link}\n\n"
                      "If you did not ask for this, you can ignore this e-mail.")
            audit("auth.reset_requested", "User", user.id, user_id=user.id, commit=True)
        flash("If that email is registered, a reset link has been sent.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html", enabled=mail_configured())


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def reset_password(token):
    try:
        data = _serializer().loads(token, max_age=1800)
        user = db.session.get(User, data["id"])
        if not user or user.password_hash[-12:] != data["h"]:
            raise BadSignature("stale")
    except (BadSignature, SignatureExpired, KeyError, TypeError):
        flash("This reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))
    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        problems = password_problems(password)
        if problems:
            error = "Password needs " + ", ".join(problems) + "."
        elif password != request.form.get("confirm_password", ""):
            error = "Passwords do not match."
        else:
            user.set_password(password)
            audit("auth.password_reset", "User", user.id, user_id=user.id)
            db.session.commit()
            flash("Your password has been changed. Please log in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", error=error)
