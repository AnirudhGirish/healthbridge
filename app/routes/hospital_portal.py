from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import update

from ..extensions import db
from ..models import EmergencyRequest
from ..models.base import utcnow
from ..services import emergency_service as sos
from ..services.audit_service import audit, notify
from ..utils.decorators import hospital_required
from ..utils.validators import clean

bp = Blueprint("hospital_portal", __name__, url_prefix="/hospital")


def distance_for(req, hospital_id):
    """Distance from this hospital to the patient, when the SOS was routed by location."""
    match = next((h for h in (req.routing or []) if h["hospital_id"] == hospital_id), None)
    return match["distance_km"] if match else None


def hospital_display_name():
    profile = current_user.hospital_profile
    return profile.hospital_name if profile else "The hospital"


@bp.route("/")
@hospital_required
def index():
    sos.refresh_open_requests()   # alert the next nearest hospital on requests nobody accepted in time
    waiting = EmergencyRequest.query.filter(
        EmergencyRequest.status == "open", EmergencyRequest.assigned_hospital_id.is_(None)
    ).order_by(EmergencyRequest.created_at.desc()).limit(200).all()
    incoming = [e for e in waiting if sos.can_hospital_see(e, current_user.id)][:100]
    assigned = EmergencyRequest.query.filter(
        EmergencyRequest.assigned_hospital_id == current_user.id,
        EmergencyRequest.status.in_(("acknowledged", "in_progress", "resolved"))
    ).order_by(EmergencyRequest.updated_at.desc()).limit(100).all()
    return render_template("hospital/dashboard.html", incoming=incoming, assigned=assigned, distance_for=distance_for)


@bp.route("/emergencies/<int:request_id>")
@hospital_required
def detail(request_id):
    req = db.session.get(EmergencyRequest, request_id) or abort(404)
    if sos.refresh_escalation(req):
        db.session.commit()
    if not sos.can_hospital_see(req, current_user.id):
        abort(404)
    # Before accepting, show only operational details; reveal patient/health information after assignment.
    return render_template("hospital/emergency_detail.html", e=req, distance_km=distance_for(req, current_user.id),
                           can_accept=(req.status == "open" and req.assigned_hospital_id is None),
                           assigned=(req.assigned_hospital_id == current_user.id))


@bp.route("/emergencies/<int:request_id>/accept", methods=["POST"])
@hospital_required
def accept(request_id):
    # Only a hospital this SOS has been sent to may accept it.
    req = db.session.get(EmergencyRequest, request_id) or abort(404)
    if sos.refresh_escalation(req):
        db.session.commit()
    if not sos.can_hospital_see(req, current_user.id) or req.assigned_hospital_id is not None:
        flash("This SOS has already been accepted or is no longer available.", "warning")
        return redirect(url_for("hospital_portal.index"))
    # Atomic claim: only one hospital can accept a particular SOS request.
    result = db.session.execute(
        update(EmergencyRequest).where(
            EmergencyRequest.id == request_id,
            EmergencyRequest.status == "open",
            EmergencyRequest.assigned_hospital_id.is_(None)
        ).values(assigned_hospital_id=current_user.id, assigned_at=utcnow(), status="acknowledged")
    )
    if result.rowcount != 1:
        db.session.rollback()
        flash("This SOS has already been accepted or is no longer available.", "warning")
        return redirect(url_for("hospital_portal.index"))
    db.session.expire(req)   # re-read the row the atomic UPDATE just changed
    notify(req.user_id, "Hospital accepted your SOS", f"{hospital_display_name()} has acknowledged your emergency request.",
           link=url_for("emergency.detail", request_id=req.id), category="emergency")
    audit("hospital.emergency_accept", "EmergencyRequest", req.id)
    db.session.commit()
    flash("SOS request accepted. Patient emergency information is now available.", "success")
    return redirect(url_for("hospital_portal.detail", request_id=request_id))


@bp.route("/emergencies/<int:request_id>/update", methods=["POST"])
@hospital_required
def update_status(request_id):
    req = db.session.get(EmergencyRequest, request_id) or abort(404)
    if req.assigned_hospital_id != current_user.id:
        abort(404)
    new_status = clean(request.form.get("status"), 20)
    if new_status not in ("in_progress", "resolved") or req.status not in ("acknowledged", "in_progress"):
        abort(400)
    req.status = new_status
    req.hospital_note = clean(request.form.get("hospital_note"), 500) or None
    notify(req.user_id, "Emergency request updated", f"{hospital_display_name()}: {new_status.replace('_', ' ').title()}.",
           link=url_for("emergency.detail", request_id=req.id), category="emergency")
    audit("hospital.emergency_status", "EmergencyRequest", req.id, f"status={new_status}")
    db.session.commit()
    flash("Emergency status updated.", "success")
    return redirect(url_for("hospital_portal.detail", request_id=req.id))
