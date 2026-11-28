"""Emergency SOS. HealthBridge only *records* a request and shows it to administrators.
It does not dispatch ambulances or alert hospitals - no such integration exists - and
the UI says so explicitly."""
from ..extensions import db
from ..models import EmergencyRequest, User
from .audit_service import audit, notify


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


def create_request(user, latitude=None, longitude=None, accuracy=None, manual_location=None, message=None):
    source = "none"
    if latitude is not None and longitude is not None:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError("Invalid coordinates.")
        source = "gps"
    elif manual_location:
        source = "manual"
    req = EmergencyRequest(user_id=user.id, latitude=latitude if source == "gps" else None,
                           longitude=longitude if source == "gps" else None,
                           accuracy_m=int(accuracy) if accuracy and source == "gps" else None,
                           manual_location=(manual_location or "")[:400] or None, location_source=source,
                           message=(message or "")[:500] or None, status="open",
                           info_snapshot=build_snapshot(user))
    db.session.add(req)
    db.session.flush()
    for admin in User.query.filter_by(role="admin", is_active=True):
        notify(admin.id, "New emergency request", f"{user.full_name} raised an SOS request.",
               link=f"/admin/emergencies#req-{req.id}", category="emergency")
    for hospital in User.query.filter_by(role="hospital", is_active=True):
        notify(hospital.id, "New SOS request", "A new emergency request is waiting for hospital acknowledgement.",
               link="/hospital/", category="emergency")
    audit("emergency.create", "EmergencyRequest", req.id, f"location_source={source}")
    return req
