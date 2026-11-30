"""Nearest-hospital SOS routing, escalation, visibility and the admin location tools.

Hospital positions are the real ones of the hospitals on the live deployment (OpenStreetMap):
KLE Suchirayu, Hubballi and SDM Hospital, Dharwad (about 10 km apart); the Bengaluru hospital has
no position (not found by the geocoder) and must be alerted last. No network: geocoding is mocked.
"""
from datetime import timedelta

import pytest

from app.extensions import db
from app.models import AuditLog, EmergencyRequest, HospitalProfile, Notification, User
from app.services import emergency_service as sos
from app.services import hospital_locator as loc
from .conftest import login, make_user

HUBLI_PATIENT = (15.3647, 75.1240)        # a patient in Hubballi city
SDM = (15.4183474, 75.0487710)            # SDM Hospital, Dharwad
SUCHIRAYU = (15.3526429, 75.1243796)      # KLE Suchirayu Hospital, Hubballi


def add_hospital(email, name, address, coords=None):
    u = make_user(email, "hospital", f"{name} desk")
    u.hospital_profile = HospitalProfile(hospital_name=name, address=address)
    if coords:
        loc.set_location(u.hospital_profile, coords[0], coords[1], name, "manual")
    db.session.commit()
    return u


@pytest.fixture()
def hospitals(app):
    return {
        "sdm": add_hospital("sdm@example.com", "SDM Hospital", "SDM Hospital, Dharwad", SDM),
        "suchirayu": add_hospital("suchirayu@example.com", "Suchirayu Hospital", "Suchirayu Hospital, Hubli", SUCHIRAYU),
        "chirayu": add_hospital("chirayu@example.com", "Chirayu Multi-Speciality Hospital", "Chirayu, Bengaluru"),
    }


def hclient(app, user):
    c = app.test_client()
    login(c, user.email)
    return c


def send_sos(pclient, coords=HUBLI_PATIENT, **extra):
    body = {"confirm": True, **extra}
    if coords:
        body.update(latitude=coords[0], longitude=coords[1], accuracy=15)
    r = pclient.post("/emergency/request", json=body)
    assert r.status_code == 200, r.get_json()
    return db.session.get(EmergencyRequest, r.get_json()["id"])


def age(req, seconds):
    req.created_at = req.created_at - timedelta(seconds=seconds)
    db.session.commit()


# ---------------------------------------------------------------- distances & ranking
def test_distance_matches_real_geography():
    assert 9 < loc.distance_km(*SDM, *SUCHIRAYU) < 11                  # Dharwad - Hubballi is ~10 km
    assert loc.distance_km(*SDM, *SDM) == 0


def test_ranking_nearest_first_unknown_location_last(app, hospitals):
    ranked = loc.rank_hospitals(*HUBLI_PATIENT)
    assert [h["name"] for h in ranked] == ["Suchirayu Hospital", "SDM Hospital", "Chirayu Multi-Speciality Hospital"]
    assert ranked[0]["distance_km"] < ranked[1]["distance_km"] and ranked[2]["distance_km"] is None
    assert ranked[0]["phone"] and "openstreetmap.org/directions" in ranked[0]["directions_url"]


# ---------------------------------------------------------------- routing to the nearest hospital
def test_sos_goes_to_the_nearest_hospital_only(app, pclient, patient, hospitals):
    req = send_sos(pclient)
    assert req.routing[0]["hospital_id"] == hospitals["suchirayu"].id and req.alert_level == 1
    notified = {n.user_id for n in Notification.query.filter_by(category="emergency")}
    assert hospitals["suchirayu"].id in notified
    assert hospitals["sdm"].id not in notified and hospitals["chirayu"].id not in notified
    near, far = hclient(app, hospitals["suchirayu"]), hclient(app, hospitals["sdm"])
    assert f"SOS #{req.id}".encode() in near.get("/hospital/").data
    assert f"SOS #{req.id}".encode() not in far.get("/hospital/").data
    assert far.get(f"/hospital/emergencies/{req.id}").status_code == 404
    far.post(f"/hospital/emergencies/{req.id}/accept")
    db.session.refresh(req)
    assert req.assigned_hospital_id is None                                  # a hospital not yet alerted cannot claim it
    page = pclient.get(f"/emergency/{req.id}").data
    assert b"Sent to the nearest hospital" in page and b"Suchirayu Hospital" in page and b"SDM Hospital" not in page


def test_escalates_to_next_nearest_when_nobody_accepts(app, pclient, patient, hospitals):
    req = send_sos(pclient)
    age(req, 125)                                                            # past the 2-minute window
    r = pclient.get(f"/emergency/{req.id}/status").get_json()               # the patient's page polls this
    assert r["alerted_count"] == 2 and [h["name"] for h in r["alerted"]] == ["Suchirayu Hospital", "SDM Hospital"]
    assert Notification.query.filter_by(user_id=hospitals["sdm"].id, category="emergency").count() == 1
    assert Notification.query.filter_by(user_id=patient.id, title="Your SOS was also sent to more hospitals").count() == 1
    assert f"SOS #{req.id}".encode() in hclient(app, hospitals["sdm"]).get("/hospital/").data
    age(req, 125)
    assert hclient(app, hospitals["chirayu"]).get(f"/hospital/emergencies/{req.id}").status_code == 200   # finally the unlocated one
    db.session.refresh(req)
    assert req.alert_level == 3
    age(req, 600)
    assert sos.refresh_escalation(req) is False                              # never beyond the list
    assert AuditLog.query.filter_by(action="emergency.escalate").count() == 2


def test_no_escalation_before_the_window(app, pclient, hospitals):
    req = send_sos(pclient)
    age(req, 90)
    assert sos.refresh_escalation(req) is False and req.alert_level == 1


def test_accepting_stops_escalation_and_hides_it_from_others(app, pclient, patient, hospitals):
    req = send_sos(pclient)
    near = hclient(app, hospitals["suchirayu"])
    assert near.post(f"/hospital/emergencies/{req.id}/accept").status_code == 302
    db.session.refresh(req)
    assert req.assigned_hospital_id == hospitals["suchirayu"].id and req.status == "acknowledged"
    age(req, 1000)
    assert sos.refresh_escalation(req) is False
    assert hclient(app, hospitals["sdm"]).get(f"/hospital/emergencies/{req.id}").status_code == 404
    info = pclient.get(f"/emergency/{req.id}/status").get_json()
    assert info["accepted"]["name"] == "Suchirayu Hospital" and info["accepted"]["phone"]
    page = pclient.get(f"/emergency/{req.id}").data
    assert b"Suchirayu Hospital is handling your request" in page and b"tel:" in page and b"Directions" in page


def test_without_gps_every_hospital_is_alerted(app, pclient, hospitals):
    req = send_sos(pclient, coords=None, manual_location="Near the bus stand, Hubballi")
    assert req.routing is None
    for h in hospitals.values():
        assert f"SOS #{req.id}".encode() in hclient(app, h).get("/hospital/").data
    assert b"Sent to all hospitals" in pclient.get(f"/emergency/{req.id}").data


def test_when_no_hospital_has_a_location_every_hospital_is_alerted(app, pclient):
    a = add_hospital("a@example.com", "Hospital A", "Somewhere")
    b = add_hospital("b@example.com", "Hospital B", "Elsewhere")
    req = send_sos(pclient)
    assert req.routing is None
    assert {n.user_id for n in Notification.query.filter_by(category="emergency")} >= {a.id, b.id}


def test_requests_from_before_routing_stay_visible_to_all(app, patient, hospitals):
    legacy = EmergencyRequest(user_id=patient.id, status="open", location_source="none", info_snapshot={})
    db.session.add(legacy)
    db.session.commit()
    assert all(sos.can_hospital_see(legacy, h.id) for h in hospitals.values())


def test_patients_only_see_their_own_request_status(app, pclient, patient2, hospitals):
    req = send_sos(pclient)
    other = app.test_client()
    login(other, patient2.email)
    assert other.get(f"/emergency/{req.id}/status").status_code == 404


# ---------------------------------------------------------------- nearest hospitals before sending
def test_nearby_api_and_emergency_page(app, pclient, hospitals):
    r = pclient.get(f"/emergency/api/nearby?lat={HUBLI_PATIENT[0]}&lon={HUBLI_PATIENT[1]}").get_json()
    assert r["ok"] and [h["name"] for h in r["hospitals"]] == ["Suchirayu Hospital", "SDM Hospital"]   # only located ones
    assert pclient.get("/emergency/api/nearby?lat=abc&lon=1").status_code == 400
    assert pclient.get("/emergency/api/nearby?lat=95&lon=1").status_code == 400
    page = pclient.get("/emergency/").data
    assert b'id="nearestCard"' in page and b"next nearest is alerted" in page


def test_nearby_api_is_for_patients_only(app, client, hospitals):
    assert client.get("/emergency/api/nearby?lat=15&lon=75").status_code in (302, 401)
    assert hclient(app, hospitals["sdm"]).get("/emergency/api/nearby?lat=15&lon=75").status_code == 403


# ---------------------------------------------------------------- admin: hospital locations
@pytest.fixture()
def aclient(app, admin):
    c = app.test_client()
    login(c, admin.email)
    return c


NEW = {"hospital_name": "SDM Hospital", "contact_name": "Front desk", "email": "new-h@example.com",
       "phone": "+91 98765 43210", "address": "SDM Hospital, Dharwad", "password": "Str0ng!Pass"}


def test_admin_adds_hospital_location_looked_up_from_address(app, aclient, monkeypatch):
    calls = []
    monkeypatch.setattr(loc, "geocode", lambda address, name=None: calls.append(address) or
                        {"lat": SDM[0], "lon": SDM[1], "label": "SDM Hospital, Dharwad, Karnataka"})
    r = aclient.post("/admin/hospitals/new", data=NEW)
    assert r.status_code == 302 and calls == ["SDM Hospital, Dharwad"]
    p = User.query.filter_by(email="new-h@example.com").one().hospital_profile
    assert p.has_location and p.location_source == "geocoded" and abs(float(p.latitude) - SDM[0]) < 1e-6
    assert b"Location set" in aclient.get(r.headers["Location"]).data


def test_admin_warned_when_address_not_found_then_enters_coordinates(app, aclient, monkeypatch):
    monkeypatch.setattr(loc, "geocode", lambda address, name=None: None)
    r = aclient.post("/admin/hospitals/new", data=NEW, follow_redirects=True)
    assert b"could not be found on the map" in r.data and b"No location yet" in r.data
    user = User.query.filter_by(email="new-h@example.com").one()
    assert not user.hospital_profile.has_location
    edit = dict(NEW, latitude="12.9716", longitude="77.5946")
    edit.pop("password")
    aclient.post(f"/admin/hospitals/{user.id}", data=edit)
    db.session.refresh(user.hospital_profile)
    assert user.hospital_profile.location_source == "manual" and float(user.hospital_profile.latitude) == 12.9716
    assert b"Set" in aclient.get("/admin/hospitals").data


def test_admin_invalid_coordinates_rejected_without_saving(app, aclient, monkeypatch):
    monkeypatch.setattr(loc, "geocode", lambda *a, **k: None)
    r = aclient.post("/admin/hospitals/new", data=dict(NEW, latitude="95", longitude="75"))
    assert r.status_code == 400 and b"decimal degrees" in r.data and b"Create hospital account" in r.data
    assert User.query.filter_by(email="new-h@example.com").count() == 0


def test_admin_lists_hospitals_missing_a_location(app, aclient, hospitals):
    page = aclient.get("/admin/hospitals").data
    assert b"1 active hospital without a location" in page and b"Missing" in page


def test_admin_sees_where_each_sos_was_sent(app, aclient, pclient, hospitals):
    send_sos(pclient)
    page = aclient.get("/admin/emergencies").data
    assert b"Suchirayu Hospital" in page and b"1 of 3 nearest hospitals alerted" in page


def test_locate_hospitals_command(app, hospitals, monkeypatch):
    monkeypatch.setattr(loc, "geocode", lambda address, name=None: {"lat": 12.9716, "lon": 77.5946, "label": "Bengaluru"}
                        if "Bengaluru" in address else None)
    result = app.test_cli_runner().invoke(args=["locate-hospitals"])
    assert "found     Chirayu" in result.output and "kept      SDM" in result.output
    assert hospitals["chirayu"].hospital_profile.has_location


def test_geocode_query_variants_simplify_the_address():
    q = loc._queries("Chirayu Multi - Speciality Hospital , Bengaluru", "Chirayu Multi - Speciality Hospital")
    assert q[0] == "Chirayu Multi - Speciality Hospital, Bengaluru"
    assert "Chirayu Multi-Speciality Hospital, Bengaluru" in q and any("Speciality" not in x for x in q)
