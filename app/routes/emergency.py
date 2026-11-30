from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db, limiter
from ..models import EmergencyRequest
from ..services import emergency_service as svc
from ..services import hospital_locator
from ..services.audit_service import audit
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned
from ..utils.validators import clean

bp = Blueprint("emergency", __name__, url_prefix="/emergency")


@bp.route("/")
@patient_required
def index():
    items = EmergencyRequest.query.filter_by(user_id=current_user.id).order_by(EmergencyRequest.created_at.desc()).all()
    return render_template("emergency/index.html", items=items, snapshot=svc.build_snapshot(current_user))


@bp.route("/request", methods=["POST"])
@patient_required
@limiter.limit("6 per hour")
def create():
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}

    def number(key):
        try:
            return float(data.get(key)) if data.get(key) not in (None, "") else None
        except (TypeError, ValueError):
            return None

    if not data.get("confirm"):
        message = "Please confirm that you want to raise an emergency request."
        if request.is_json:
            return jsonify(ok=False, error=message), 400
        flash(message, "danger")
        return redirect(url_for("emergency.index"))
    try:
        req = svc.create_request(current_user, number("latitude"), number("longitude"), number("accuracy"),
                                 clean(str(data.get("manual_location") or ""), 400),
                                 clean(str(data.get("message") or ""), 500))
    except ValueError as exc:
        db.session.rollback()
        if request.is_json:
            return jsonify(ok=False, error=str(exc)), 400
        flash(str(exc), "danger")
        return redirect(url_for("emergency.index"))
    db.session.commit()
    url = url_for("emergency.detail", request_id=req.id)
    if request.is_json:
        return jsonify(ok=True, id=req.id, status=req.status, redirect=url)
    return redirect(url)


@bp.route("/<int:request_id>")
@patient_required
def detail(request_id):
    req = get_owned(EmergencyRequest, request_id)
    if svc.refresh_escalation(req):
        db.session.commit()
    return render_template("emergency/detail.html", e=req, info=svc.status_payload(req))


@bp.route("/<int:request_id>/status")
@patient_required
@limiter.limit("120 per minute")
def status(request_id):
    """Live status for the request page: escalates to the next nearest hospital when due."""
    req = get_owned(EmergencyRequest, request_id)
    if svc.refresh_escalation(req):
        db.session.commit()
    return jsonify(ok=True, **svc.status_payload(req))


@bp.route("/api/nearby")
@patient_required
@limiter.limit("60 per minute")
def nearby():
    """Nearest hospitals to a position (computed in the app; the position is not stored or sent anywhere)."""
    try:
        lat, lon = float(request.args.get("lat", "")), float(request.args.get("lon", ""))
    except ValueError:
        return jsonify(ok=False, error="A valid location is required."), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify(ok=False, error="A valid location is required."), 400
    return jsonify(ok=True, hospitals=hospital_locator.nearest(lat, lon, limit=3))


@bp.route("/<int:request_id>/cancel", methods=["POST"])
@patient_required
def cancel(request_id):
    req = get_owned(EmergencyRequest, request_id)
    if req.status in ("open", "acknowledged", "in_progress"):
        req.status = "cancelled"
        audit("emergency.cancel", "EmergencyRequest", req.id)
        db.session.commit()
        flash("Emergency request cancelled.", "info")
    return redirect(url_for("emergency.detail", request_id=req.id))
