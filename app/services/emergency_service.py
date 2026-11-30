"""Emergency SOS with nearest-hospital routing.

When the patient's GPS location is known, the request goes to the NEAREST hospital first. If no
hospital has accepted it after SOS_ESCALATE_SECONDS (default 2 minutes), the next nearest is alerted
as well, and so on, so a request can never sit with one hospital that does not respond. Without a GPS
location the nearest hospital cannot be known, so every hospital is alerted at once. Administrators
see every request. HealthBridge does not dispatch ambulances - the UI says so explicitly.

Escalation is evaluated whenever the request is looked at (the patient's request page polls every few
seconds, and hospital and admin dashboards check on load), so it works on serverless hosting with no
background workers. `flask --app run escalate-sos` does the same from a scheduler if wanted.
"""
from flask import current_app, url_for

from ..extensions import db
from ..models import EmergencyRequest, User, utcnow
from . import hospital_locator
from .audit_service import audit, notify

ACTIVE = ("open", "acknowledged", "in_progress")


def build_snapshot(user):
    """Information the user has agreed to share in an emergency."""
    user.ensure_related()
    snap = {"name": user.full_name, "phone": user.phone}
    ec = user.emergency_contact
    if ec and (ec.name or ec.phone):
        snap["emergency_contact"] = {"name": ec.name, "phone": ec.phone, "relationship": ec.relationship}
    if user.profile.share_medical_in_emergency:
        mb = user.medical_background
        snap["medical_shared"] = True
        snap["blood_group"] = mb.blood_group
        snap["allergies"] = mb.allergies
        snap["conditions"] = mb.conditions
        snap["current_medications"] = mb.current_medications
    else:
        snap["medical_shared"] = False
    return snap


def _interval():
    return max(30, int(current_app.config.get("SOS_ESCALATE_SECONDS", 120)))


def routed(req):
    """True when this request uses nearest-hospital routing (it had a GPS location)."""
    return bool(req.routing)


def alerted_ids(req):
    """Hospital accounts that have been alerted so far. None means "every hospital" (no GPS, or a
    request created before routing existed)."""
    if not routed(req):
        return None
    return [h["hospital_id"] for h in req.routing[: max(1, req.alert_level or 1)]]


def can_hospital_see(req, hospital_id):
    """A hospital sees an unclaimed request only once it has been alerted; afterwards only the
    hospital that accepted it sees it."""
    if req.assigned_hospital_id is not None:
        return req.assigned_hospital_id == hospital_id
    if req.status != "open":
        return False
    ids = alerted_ids(req)
    return ids is None or hospital_id in ids


def _alert(req, hospitals):
    for h in hospitals:
        dist = f" about {h['distance_km']} km from your hospital" if h.get("distance_km") is not None else ""
        notify(h["hospital_id"], "New SOS request", f"A patient{dist} needs help. Review and accept it now.",
               link=url_for("hospital_portal.detail", request_id=req.id), category="emergency")


def refresh_escalation(req, now=None):
    """Alert the next nearest hospital(s) if nobody has accepted in time. Returns True if it changed."""
    if not routed(req) or req.status != "open" or req.assigned_hospital_id is not None:
        return False
    total = len(req.routing)
    level = max(1, req.alert_level or 1)
    if level >= total:
        return False
    elapsed = ((now or utcnow()) - req.created_at).total_seconds()
    due = min(total, 1 + int(elapsed // _interval()))
    if due <= level:
        return False
    newly = req.routing[level:due]
    req.alert_level = due
    _alert(req, newly)
    names = ", ".join(h["name"] for h in newly)
    notify(req.user_id, "Your SOS was also sent to more hospitals",
           f"No hospital had accepted yet, so it was also sent to {names}.",
           link=url_for("emergency.detail", request_id=req.id), category="emergency")
    audit("emergency.escalate", "EmergencyRequest", req.id, f"alerted={due}/{total}", user_id=req.user_id)
    return True


def refresh_open_requests():
    """Escalate every open, unclaimed, routed request that is due (used by dashboards and the CLI)."""
    changed = 0
    for req in EmergencyRequest.query.filter(EmergencyRequest.status == "open",
                                             EmergencyRequest.assigned_hospital_id.is_(None)).all():
        if refresh_escalation(req):
            changed += 1
    if changed:
        db.session.commit()
    return changed


def create_request(user, latitude=None, longitude=None, accuracy=None, manual_location=None, message=None):
    source = "none"
    if latitude is not None and longitude is not None:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Invalid coordinates.")
        source = "gps"
    elif manual_location:
        source = "manual"

    routing = hospital_locator.rank_hospitals(latitude, longitude) if source == "gps" else []
    # Only route by distance when at least one hospital has a known location; otherwise alert all.
    if not any(h["distance_km"] is not None for h in routing):
        routing = []
    req = EmergencyRequest(user_id=user.id, latitude=latitude if source == "gps" else None,
                           longitude=longitude if source == "gps" else None,
                           accuracy_m=int(accuracy) if accuracy and source == "gps" else None,
                           manual_location=(manual_location or "")[:400] or None, location_source=source,
                           message=(message or "")[:500] or None, status="open",
                           info_snapshot=build_snapshot(user), routing=routing or None,
                           alert_level=1 if routing else 0)
    db.session.add(req)
    db.session.flush()
    for admin in User.query.filter_by(role="admin", is_active=True):
        notify(admin.id, "New emergency request", f"{user.full_name} raised an SOS request.",
               link=f"/admin/emergencies#req-{req.id}", category="emergency")
    if routing:
        _alert(req, routing[:1])
        detail = f"nearest={routing[0]['hospital_id']} {routing[0]['distance_km']}km of {len(routing)}"
    else:
        _alert(req, [hospital_locator.hospital_card(u, p) for u, p in hospital_locator.active_hospitals()])
        detail = "all hospitals (no GPS location)" if source != "gps" else "all hospitals (no hospital locations set)"
    audit("emergency.create", "EmergencyRequest", req.id, f"location_source={source}; routed to {detail}")
    return req


def status_payload(req):
    """What the patient's request page shows (also served as JSON for live updates)."""
    accepted = None
    if req.assigned_hospital_id:
        hosp = db.session.get(User, req.assigned_hospital_id)
        if hosp:
            match = next((h for h in (req.routing or []) if h["hospital_id"] == hosp.id), None)
            accepted = hospital_locator.hospital_card(hosp, hosp.hospital_profile,
                                                      match["distance_km"] if match else None)
    alerted = req.routing[: max(1, req.alert_level or 1)] if routed(req) else None
    waiting = routed(req) and req.status == "open" and not req.assigned_hospital_id
    next_in = None
    if waiting and (req.alert_level or 1) < len(req.routing):
        next_in = max(0, int((req.alert_level or 1) * _interval() - (utcnow() - req.created_at).total_seconds()))
    return {"id": req.id, "status": req.status, "accepted": accepted, "alerted": alerted,
            "routed": routed(req), "alerted_count": len(alerted) if alerted else None,
            "total_hospitals": len(req.routing) if routed(req) else None, "next_escalation_in": next_in,
            "hospital_note": req.hospital_note}
