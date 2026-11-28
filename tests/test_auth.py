from app.models import AuditLog, User
from .conftest import PW, login, make_user

REG = {"full_name": "New Person", "email": "New@Example.com", "phone": "+91 99999 11111", "date_of_birth": "1990-01-01",
       "password": PW, "confirm_password": PW, "accept_terms": "1", "consent_health": "1"}


def test_register_success_and_password_is_hashed(client, app):
    r = client.post("/register", data=REG)
    assert r.status_code == 302
    u = User.query.filter_by(email="new@example.com").one()
    assert u.role == "patient" and u.password_hash != PW and not u.password_hash.startswith(PW)
    assert u.check_password(PW)
    assert AuditLog.query.filter_by(action="auth.register").count() == 1
    assert u.terms_accepted_at and u.health_consent_at and u.terms_version == app.config["TERMS_VERSION"]


def test_registration_requires_both_consents_and_adulthood(client):
    for missing, msg in (("accept_terms", b"agree to the Terms"), ("consent_health", b"needs your consent")):
        data = {k: v for k, v in REG.items() if k != missing}
        r = client.post("/register", data=data)
        assert r.status_code == 400 and msg in r.data
    from datetime import date
    minor = date.today().replace(year=date.today().year - 16).isoformat()
    r = client.post("/register", data=dict(REG, date_of_birth=minor))
    assert r.status_code == 400 and b"18 or older" in r.data
    assert User.query.count() == 0


def test_duplicate_email_prevented(client, app):
    client.post("/register", data=REG)
    r = client.post("/register", data=dict(REG, email="new@example.com"))
    assert r.status_code == 400 and b"already exists" in r.data
    assert User.query.count() == 1


def test_registration_validation(client):
    for bad, key in [({"password": "weak", "confirm_password": "weak"}, b"Password needs"), ({"confirm_password": "Other1!aaa"}, b"do not match"),
                     ({"email": "not-an-email"}, b"valid email"), ({"phone": "abc"}, b"valid phone"),
                     ({"date_of_birth": "2999-01-01"}, b"valid date of birth"), ({"full_name": ""}, b"full name")]:
        r = client.post("/register", data=dict(REG, **bad))
        assert r.status_code == 400 and key in r.data, bad
    assert User.query.count() == 0


def test_login_logout_and_session(client, patient):
    assert client.get("/dashboard").status_code == 302  # protected
    r = login(client, patient.email)
    assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
    assert client.get("/dashboard").status_code == 200
    assert client.post("/logout").status_code == 302
    assert client.get("/dashboard").status_code == 302


def test_wrong_password_and_unknown_user_same_message(client, patient):
    a = login(client, patient.email, "Wrong!Pass1")
    b = login(client, "nobody@example.com", "Wrong!Pass1")
    assert a.status_code == b.status_code == 401
    assert b"Incorrect email or password" in a.data and b"Incorrect email or password" in b.data


def test_open_redirect_blocked(client, patient):
    r = client.post("/login?next=//evil.example", data={"email": patient.email, "password": PW})
    assert r.headers["Location"].endswith("/dashboard")


def test_deactivated_user_cannot_login(client, patient):
    patient.is_active = False
    from app.extensions import db
    db.session.commit()
    assert login(client, patient.email).status_code == 401


def test_role_based_access(app, patient, doctor, admin):
    for email, allowed, denied in [("pat@example.com", ["/dashboard", "/symptoms/"], ["/doctor/", "/admin/"]),
                                   ("doc@example.com", ["/doctor/"], ["/dashboard", "/admin/", "/reports/", "/emergency/"]),
                                   ("admin@example.com", ["/admin/", "/admin/users"], ["/dashboard", "/doctor/", "/reports/"])]:
        c = app.test_client()
        login(c, email)
        for url in allowed:
            assert c.get(url).status_code == 200, (email, url)
        for url in denied:
            assert c.get(url).status_code == 403, (email, url)


def test_admin_post_routes_forbidden_for_patient(pclient):
    assert pclient.post("/admin/users/1/toggle").status_code == 403
    assert pclient.post("/admin/emergencies/1", data={"status": "resolved"}).status_code == 403


def test_csrf_enforced_when_enabled(app, patient):
    app.config["WTF_CSRF_ENABLED"] = True
    c = app.test_client()
    r = c.post("/login", data={"email": patient.email, "password": PW})
    assert r.status_code == 400


def test_password_reset_disabled_without_mail(client):
    r = client.get("/forgot-password")
    assert b"coming soon" in r.data and b"Send reset link" not in r.data
    assert b"Forgot password?" not in client.get("/login").data      # no dead link when e-mail is off


def test_change_password(pclient, patient):
    r = pclient.post("/settings/password", data={"current_password": "bad", "new_password": "N3w!Passw0rd", "confirm_password": "N3w!Passw0rd"})
    assert patient.check_password(PW)
    pclient.post("/settings/password", data={"current_password": PW, "new_password": "N3w!Passw0rd", "confirm_password": "N3w!Passw0rd"})
    from app.extensions import db
    db.session.refresh(patient)
    assert patient.check_password("N3w!Passw0rd")


def test_data_persists_across_logout_login(app, patient):
    c = app.test_client()
    login(c, patient.email)
    c.post("/health/add", data={"measured_at": "2025-01-02T08:00", "weight": "70.5"})
    c.post("/logout")
    c2 = app.test_client()
    login(c2, patient.email)
    assert b"70.5" in c2.get("/health/").data
