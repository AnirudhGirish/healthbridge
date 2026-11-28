import threading
from datetime import time

from app.extensions import db
from app.models import Appointment, DoctorAvailability
from app.services import appointment_service as svc
from .conftest import login, make_user, next_weekday


def book(client, doctor, day, hhmm="09:00", reason="checkup"):
    return client.post("/appointments/book", data={"doctor_id": doctor.id, "date": day.isoformat(), "time": hhmm, "reason": reason})


def test_doctor_search_and_filters(pclient, doctor):
    assert b"Test Doctor" in pclient.get("/doctors/").data
    assert b"Test Doctor" in pclient.get("/doctors/?q=general").data
    assert b"Test Doctor" not in pclient.get("/doctors/?q=zzzz").data
    assert b"Test Doctor" in pclient.get("/doctors/?max_fee=600").data
    assert b"Test Doctor" not in pclient.get("/doctors/?max_fee=100").data
    assert b"Test Doctor" in pclient.get("/doctors/?day=2").data
    assert b"Sample data" in pclient.get(f"/doctors/{doctor.id}").data   # sample doctors are labelled


def test_slots_api_and_booking_flow(pclient, patient, doctor):
    day = next_weekday(0)
    slots = pclient.get(f"/doctors/{doctor.id}/api/slots?date={day}").get_json()["slots"]
    assert [s["value"] for s in slots] == ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"]
    r = book(pclient, doctor, day, "10:00")
    assert r.status_code == 302 and "/appointments/" in r.headers["Location"]
    a = Appointment.query.one()
    assert a.status == "pending" and a.patient_id == patient.id and a.slot_key
    assert "10:00" not in [s["value"] for s in pclient.get(f"/doctors/{doctor.id}/api/slots?date={day}").get_json()["slots"]]
    assert b"Booking confirmation" in pclient.get(r.headers["Location"]).data
    assert b"Dr. Test Doctor" in pclient.get("/appointments/").data


def test_duplicate_and_invalid_bookings_prevented(app, pclient, patient2, doctor):
    day = next_weekday(1)
    assert book(pclient, doctor, day, "09:00").status_code == 302
    r = book(pclient, doctor, day, "09:00")                         # same patient, same slot
    assert Appointment.query.count() == 1
    c2 = app.test_client(); login(c2, patient2.email)
    r = c2.post("/appointments/book", data={"doctor_id": doctor.id, "date": day.isoformat(), "time": "09:00"}, follow_redirects=True)
    assert b"not available" in r.data and Appointment.query.count() == 1
    for t in ("08:00", "09:15", "13:00", "junk"):                    # outside hours / not on the slot grid / invalid
        book(pclient, doctor, day, t)
    assert Appointment.query.count() == 1
    from datetime import timedelta
    book(pclient, doctor, day.replace(year=day.year - 1), "09:00")   # past
    book(pclient, doctor, day + timedelta(days=90), "09:00")         # beyond booking window
    assert Appointment.query.count() == 1


def test_unique_slot_key_blocks_double_booking_at_db_level(app, patient, patient2, doctor):
    day = next_weekday(2)
    svc.book(patient.id, doctor.id, day, time(9, 0))
    db.session.commit()
    # simulate a racing request that slipped past the application check
    clash = Appointment(patient_id=patient2.id, doctor_id=doctor.id, appt_date=day, start_time=time(9, 0), status="pending",
                        slot_key=Appointment.make_slot_key(doctor.id, day, time(9, 0)))
    db.session.add(clash)
    from sqlalchemy.exc import IntegrityError
    import pytest
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_simultaneous_booking_only_one_wins(app, doctor):
    """Real concurrent requests against the database: exactly one succeeds."""
    users = [make_user(f"race{i}@example.com", "patient", f"Racer {i}") for i in range(6)]
    day = next_weekday(3)
    uid_doc = doctor.id
    results, barrier = [], threading.Barrier(len(users))

    def worker(uid):
        with app.app_context():
            barrier.wait()
            try:
                svc.book(uid, uid_doc, day, time(10, 0))
                db.session.commit()
                results.append("ok")
            except svc.BookingError:
                db.session.rollback()
                results.append("blocked")
            finally:
                db.session.remove()

    if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite"):
        import pytest; pytest.skip("needs a real database server (PostgreSQL/MySQL) for concurrent connections")
    threads = [threading.Thread(target=worker, args=(u.id,)) for u in users]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("blocked") == len(users) - 1
    db.session.rollback()  # end this session's old REPEATABLE READ snapshot so it sees the workers' commits
    assert Appointment.query.filter_by(doctor_id=uid_doc, appt_date=day).count() == 1


def test_cancel_frees_slot_and_reschedule(app, pclient, patient2, doctor):
    day = next_weekday(4)
    book(pclient, doctor, day, "09:00")
    a = Appointment.query.one()
    # reschedule to another slot -> back to pending, old slot freed
    r = pclient.post(f"/appointments/{a.id}/reschedule", data={"date": day.isoformat(), "time": "11:00"})
    db.session.refresh(a)
    assert a.start_time == time(11, 0) and a.status == "pending" and a.slot_key.endswith("11:00")
    c2 = app.test_client(); login(c2, patient2.email)
    assert book(c2, doctor, day, "09:00").status_code == 302          # freed slot is bookable
    assert Appointment.query.count() == 2
    # reschedule onto someone else's slot fails
    pclient.post(f"/appointments/{a.id}/reschedule", data={"date": day.isoformat(), "time": "09:00"})
    db.session.refresh(a)
    assert a.start_time == time(11, 0)
    # cancel
    pclient.post(f"/appointments/{a.id}/cancel")
    db.session.refresh(a)
    assert a.status == "cancelled" and a.slot_key is None
    assert "11:00" in [s["value"] for s in pclient.get(f"/doctors/{doctor.id}/api/slots?date={day}").get_json()["slots"]]
    assert pclient.post(f"/appointments/{a.id}/reschedule", data={"date": day.isoformat(), "time": "10:00"}).status_code == 302
    db.session.refresh(a)
    assert a.status == "cancelled"                                    # cancelled ones cannot be revived


def test_doctor_accept_reject_and_isolation(app, pclient, patient, doctor):
    other = make_user("doc2@example.com", "doctor", "Dr. Other")
    from app.models import Doctor
    other_doc = Doctor(user=other, consultation_fee=100); db.session.add(other_doc); db.session.commit()
    day = next_weekday(0)
    book(pclient, doctor, day, "09:00"); book(pclient, doctor, day, "09:30")
    a1, a2 = Appointment.query.order_by(Appointment.id).all()
    dc = app.test_client(); login(dc, "doc@example.com")
    assert b"Pat Ient" in dc.get("/doctor/").data
    dc.post(f"/doctor/appointments/{a1.id}/accept")
    dc.post(f"/doctor/appointments/{a2.id}/reject")
    db.session.refresh(a1); db.session.refresh(a2)
    assert a1.status == "confirmed" and a2.status == "rejected" and a2.slot_key is None
    from app.models import Notification
    assert Notification.query.filter_by(user_id=patient.id).count() == 2
    oc = app.test_client(); login(oc, "doc2@example.com")           # another doctor cannot act on it
    assert oc.post(f"/doctor/appointments/{a1.id}/reject").status_code == 404
    assert b"Pat Ient" not in oc.get("/doctor/").data
    db.session.refresh(a1); assert a1.status == "confirmed"
    # patient cannot use doctor endpoints
    assert pclient.post(f"/doctor/appointments/{a1.id}/accept").status_code == 403


def test_doctor_manages_availability(app, doctor):
    dc = app.test_client(); login(dc, "doc@example.com")
    n = len(doctor.availability)
    block = doctor.availability[0]
    dc.post(f"/doctor/availability/{block.id}/delete")
    db.session.expire_all()
    assert len(doctor.availability) == n - 1
    wd = block.weekday
    dc.post("/doctor/availability/add", data={"weekday": wd, "start_time": "14:00", "end_time": "16:00", "slot_minutes": 30})
    db.session.expire_all(); assert len(doctor.availability) == n
    dc.post("/doctor/availability/add", data={"weekday": wd, "start_time": "15:00", "end_time": "17:00", "slot_minutes": 30})  # overlap
    db.session.expire_all(); assert len(doctor.availability) == n
    day = next_weekday(wd)
    assert [s.strftime("%H:%M") for s in svc.generate_slots(doctor, day)][:2] in (["14:00", "14:30"], ["09:00", "09:30"])
    other = app.test_client(); other_user = make_user("p3@example.com"); login(other, other_user.email)
    assert other.post("/doctor/availability/add", data={"weekday": 0}).status_code == 403


def test_cannot_see_or_cancel_other_users_appointment(app, pclient, patient2, doctor):
    book(pclient, doctor, next_weekday(0), "09:00")
    a = Appointment.query.one()
    c2 = app.test_client(); login(c2, patient2.email)
    assert c2.get(f"/appointments/{a.id}").status_code == 404
    assert c2.post(f"/appointments/{a.id}/cancel").status_code == 404
