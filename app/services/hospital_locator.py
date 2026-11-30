"""Hospital locations and distances for nearest-hospital SOS routing.

* Distances are great-circle (Haversine) distances computed inside the app - the patient's
  location is never sent to any outside service.
* Hospital addresses can be turned into map positions with OpenStreetMap's Nominatim geocoder.
  Only the hospital's own address is sent. Usage policy honoured: an identifying User-Agent,
  one request at a time, results stored so each address is looked up once.
  https://operations.osmfoundation.org/policies/nominatim/
"""
import math
import re
import time

import requests
from flask import current_app

from ..models import HospitalProfile, User

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
EARTH_RADIUS_KM = 6371.0088
_last_call = [0.0]


def distance_km(lat1, lon1, lat2, lon2):
    """Great-circle distance between two points in kilometres."""
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dp, dl = p2 - p1, math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def active_hospitals():
    """(user, profile) for every active hospital account."""
    users = User.query.filter_by(role="hospital", is_active=True).order_by(User.id).all()
    return [(u, u.hospital_profile) for u in users]


def hospital_card(user, profile, km=None):
    name = profile.hospital_name if profile else user.full_name
    card = {"hospital_id": user.id, "name": name, "distance_km": round(km, 1) if km is not None else None,
            "address": profile.address if profile else None, "phone": user.phone}
    if profile and profile.has_location:
        card["directions_url"] = (f"https://www.openstreetmap.org/directions?to="
                                  f"{float(profile.latitude):.6f}%2C{float(profile.longitude):.6f}")
    return card


def rank_hospitals(lat, lon):
    """All active hospitals ordered by distance from (lat, lon). Hospitals whose location is
    unknown come last (they are still alerted if nearer ones do not respond)."""
    located, unknown = [], []
    for user, profile in active_hospitals():
        if profile and profile.has_location and lat is not None and lon is not None:
            located.append(hospital_card(user, profile, distance_km(lat, lon, profile.latitude, profile.longitude)))
        else:
            unknown.append(hospital_card(user, profile))
    located.sort(key=lambda h: h["distance_km"])
    return located + unknown


def nearest(lat, lon, limit=3):
    return [h for h in rank_hospitals(lat, lon) if h["distance_km"] is not None][:limit]


# ---------------------------------------------------------------- geocoding
def _queries(address, name=None):
    """Progressively simpler versions of an address, most specific first."""
    base = re.sub(r"\s+", " ", (address or "").replace(" ,", ",")).strip(" ,")
    out = [base]
    if name and name.lower() not in base.lower():
        out.insert(0, f"{name}, {base}")
    simplified = re.sub(r"\s*-\s*", "-", base)              # "Multi - Speciality" -> "Multi-Speciality"
    out.append(simplified)
    out.append(re.sub(r"\b(multi[- ]?speciality|super[- ]?speciality|hospital)\b", "", simplified, flags=re.I).strip(" ,-"))
    seen, unique = set(), []
    for q in out:
        if q and q.lower() not in seen:
            seen.add(q.lower())
            unique.append(q)
    return unique


def geocode(address, name=None):
    """{"lat", "lon", "label"} for an address in India, or None when it cannot be found.
    Never raises: lookups are best-effort and the admin can always enter coordinates."""
    contact = current_app.config.get("CONTACT_EMAIL") or "admin"
    headers = {"User-Agent": f"HealthBridge/1.0 (hospital address lookup; {contact})"}
    for query in _queries(address, name):
        wait = 1.1 - (time.monotonic() - _last_call[0])      # Nominatim policy: max 1 request per second
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.monotonic()
        try:
            resp = requests.get(NOMINATIM_URL, timeout=10, headers=headers,
                                params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "in"})
            resp.raise_for_status()
            hits = resp.json()
        except Exception as exc:  # noqa: BLE001 - network problems must not break saving a hospital
            current_app.logger.warning("Geocoding failed for %r: %s", query, exc)
            return None
        if hits:
            hit = hits[0]
            return {"lat": round(float(hit["lat"]), 6), "lon": round(float(hit["lon"]), 6),
                    "label": str(hit.get("display_name", ""))[:300]}
    return None


def set_location(profile, lat=None, lon=None, label=None, source=None):
    profile.latitude, profile.longitude = lat, lon
    profile.location_label = label
    profile.location_source = source if lat is not None else None


def valid_coordinates(lat, lon):
    return lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)


def located_count():
    return HospitalProfile.query.filter(HospitalProfile.latitude.isnot(None), HospitalProfile.longitude.isnot(None)).count()
