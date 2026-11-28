"""Storage backends, live medical references (MedlinePlus), privacy of outbound calls,
security headers, health check and chat hardening. External HTTP is mocked - no network."""
from types import SimpleNamespace

import pytest

from app.models import AuditLog, MedicalReference, MedicalReport, SymptomAssessment
from .conftest import login
from .test_documents import BLOOD, text_pdf, upload

MEDLINE_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<nlmSearchResult><list num="1">
 <document rank="0" url="https://medlineplus.gov/urinarytractinfections.html">
  <content name="title">Urinary Tract Infections</content>
  <content name="FullSummary">&lt;p&gt;A UTI is an infection in any part of the urinary system.&lt;/p&gt;</content>
 </document>
 <document rank="1" url="https://evil.example.com/x"><content name="title">Not trusted</content></document>
</list></nlmSearchResult>"""


# ---------------------------------------------------------------- Supabase Storage backend
class FakeStorage:
    """Minimal in-memory imitation of the Supabase Storage REST API."""
    def __init__(self):
        self.objects, self.calls = {}, []

    def post(self, url, data=None, json=None, headers=None, timeout=None):
        self.calls.append(("POST", url, headers))
        if "/object/" in url:
            self.objects[url.split("/object/", 1)[1]] = data
            return SimpleNamespace(status_code=200, text="{}", json=lambda: {})
        return SimpleNamespace(status_code=200, text="{}", json=lambda: {})

    def get(self, url, headers=None, timeout=None, params=None):
        self.calls.append(("GET", url, headers))
        key = url.split("/object/", 1)[1]
        if key not in self.objects:
            return SimpleNamespace(status_code=404, text="not found", content=b"")
        return SimpleNamespace(status_code=200, text="", content=self.objects[key])

    def delete(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("DELETE", url, headers))
        for k in json["prefixes"]:
            self.objects.pop(url.split("/object/", 1)[1] + "/" + k, None)
        return SimpleNamespace(status_code=200, text="[]")


@pytest.fixture()
def supabase(app, monkeypatch):
    from app.services import storage_service
    fake = FakeStorage()
    app.config.update(STORAGE_BACKEND="supabase", SUPABASE_URL="https://proj.supabase.co",
                      SUPABASE_SECRET_KEY="sb_secret_test", SUPABASE_BUCKET="medical-reports")
    monkeypatch.setattr(storage_service.requests, "post", fake.post)
    monkeypatch.setattr(storage_service.requests, "get", fake.get)
    monkeypatch.setattr(storage_service.requests, "delete", fake.delete)
    return fake


def test_reports_go_to_private_supabase_bucket(app, pclient, supabase):
    import os
    assert upload(pclient, text_pdf(BLOOD), "cbc.pdf").get_json()["ok"]
    rep = MedicalReport.query.one()
    assert rep.storage_backend == "supabase"
    key = f"medical-reports/{rep.user_id}/{rep.stored_filename}"
    assert key in supabase.objects and "cbc" not in key          # random name, never the file name
    assert not os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], str(rep.user_id)))
    # served only through the owner-checked route
    resp = pclient.get(f"/reports/{rep.id}/file")
    assert resp.status_code == 200 and resp.data.startswith(b"%PDF") and resp.headers["Cache-Control"] == "private, no-store"
    # new sb_secret_ keys go in the apikey header only
    _, _, headers = supabase.calls[0]
    assert headers["apikey"] == "sb_secret_test" and "Authorization" not in headers
    # delete removes the object
    pclient.post(f"/reports/{rep.id}/delete")
    assert key not in supabase.objects


def test_rejected_upload_never_reaches_storage(pclient, supabase):
    from .test_documents import RESUME
    upload(pclient, text_pdf(RESUME), "resume.pdf")
    assert supabase.objects == {} and not [c for c in supabase.calls if c[0] == "POST"]


def test_storage_outage_fails_cleanly(app, pclient, monkeypatch):
    from app.services import storage_service
    app.config.update(STORAGE_BACKEND="supabase", SUPABASE_URL="https://proj.supabase.co", SUPABASE_SECRET_KEY="k")
    monkeypatch.setattr(storage_service.requests, "post",
                        lambda *a, **k: SimpleNamespace(status_code=500, text="boom"))
    r = upload(pclient, text_pdf(BLOOD), "cbc.pdf")
    assert r.status_code == 503 and "storage" in r.get_json()["error"].lower()
    assert MedicalReport.query.count() == 0


def test_legacy_local_reports_still_served_after_switching_backend(app, pclient, supabase):
    app.config["STORAGE_BACKEND"] = "local"
    upload(pclient, text_pdf(BLOOD), "old.pdf")
    rep = MedicalReport.query.one()
    assert rep.storage_backend == "local"
    app.config["STORAGE_BACKEND"] = "supabase"
    assert pclient.get(f"/reports/{rep.id}/file").status_code == 200


def test_ensure_bucket_makes_public_bucket_private(app, monkeypatch):
    from app.services import storage_service
    app.config.update(STORAGE_BACKEND="supabase", SUPABASE_URL="https://p.supabase.co", SUPABASE_SECRET_KEY="eyJ.legacy.jwt")
    sent = []
    monkeypatch.setattr(storage_service.requests, "post",
                        lambda url, **k: SimpleNamespace(status_code=409, text="The resource already exists"))
    monkeypatch.setattr(storage_service.requests, "get",
                        lambda url, **k: SimpleNamespace(status_code=200, text="", json=lambda: {"public": True}))
    monkeypatch.setattr(storage_service.requests, "put",
                        lambda url, json=None, headers=None, timeout=None: sent.append((json, headers)) or SimpleNamespace(status_code=200, text=""))
    assert "made private" in storage_service.ensure_bucket()
    body, headers = sent[0]
    assert body["public"] is False and headers["Authorization"] == "Bearer eyJ.legacy.jwt"


def test_account_deletion_removes_supabase_files(app, pclient, patient, supabase):
    upload(pclient, text_pdf(BLOOD), "cbc.pdf")
    assert supabase.objects
    pclient.post("/settings/delete-account", data={"password": "Str0ng!Pass"})
    assert supabase.objects == {}


# ---------------------------------------------------------------- live medical references
def _medline(app, monkeypatch, record=None):
    from app.services import medical_reference_service as mrs
    app.config["MEDLINEPLUS_ENABLED"] = True

    def fake_get(url, params=None, timeout=None, headers=None):
        if record is not None:
            record.append(params["term"])
        return SimpleNamespace(content=MEDLINE_XML, raise_for_status=lambda: None)
    monkeypatch.setattr(mrs.requests, "get", fake_get)
    return mrs


def test_medlineplus_topics_retrieved_cached_and_filtered(app, monkeypatch):
    calls = []
    mrs = _medline(app, monkeypatch, calls)
    ref = mrs.get_medical_reference("burning urination", with_ai=False)
    assert ref["topics"][0]["url"] == "https://medlineplus.gov/urinarytractinfections.html"
    assert "infection in any part" in ref["topics"][0]["summary"] and "<p>" not in ref["topics"][0]["summary"]
    assert all("evil.example.com" not in t["url"] for t in ref["topics"])     # only medlineplus.gov links
    assert ref["sources"][0]["title"].endswith("(MedlinePlus)")
    again = mrs.get_medical_reference("Burning Urination", with_ai=False)
    assert again["cached"] and len(calls) == 1 and MedicalReference.query.count() == 1


def test_medlineplus_failure_never_breaks_assessment(app, pclient, monkeypatch):
    from app.services import medical_reference_service as mrs
    app.config["MEDLINEPLUS_ENABLED"] = True
    monkeypatch.setattr(mrs.requests, "get", lambda *a, **k: (_ for _ in ()).throw(TimeoutError("down")))
    r = pclient.post("/symptoms/assess", data={"description": "fever and cough", "onset": "Today", "severity": "Mild",
                                               "progression": "Staying the same", "experienced_before": "No"})
    assert r.status_code == 302 and SymptomAssessment.query.count() == 1


def test_only_medical_terms_leave_the_server(app, pclient, monkeypatch):
    sent = []
    _medline(app, monkeypatch, sent)
    description = "Rahul here, I have a sharp pain near my right toe and fever since yesterday"
    pclient.post("/symptoms/assess", data={"description": description, "onset": "Yesterday", "severity": "Moderate",
                                           "progression": "Staying the same", "experienced_before": "No"})
    assert sent, "recognised symptoms should be looked up"
    for term in sent:
        assert term != description and "Rahul" not in term and "rahul" not in term.lower()
        assert len(term) <= 80
    a = SymptomAssessment.query.one()
    assert a.ai_analysis.get("references")
    page = pclient.get(f"/symptoms/{a.id}").data
    assert b"medlineplus.gov" in page and b"trusted sources" in page


def test_ai_flagged_phrase_gets_live_reference(app, pclient, monkeypatch):
    from app.services import ai_symptom_service
    sent = []
    _medline(app, monkeypatch, sent)
    monkeypatch.setattr(ai_symptom_service, "analyze_patient_symptoms", lambda text: {
        "extracted_symptoms": [], "present_symptoms": [], "unrecognized_phrases": ["tingling in fingertips"],
        "possible_matches": [], "follow_up_questions": ["Is the tingling in both hands?"]})
    pclient.post("/symptoms/assess", data={"description": "my fingertips keep tingling", "onset": "Today",
                                           "severity": "Mild", "progression": "Staying the same", "experienced_before": "No"})
    assert "tingling in fingertips" in sent
    a = SymptomAssessment.query.one()
    page = pclient.get(f"/symptoms/{a.id}").data
    assert b"Is the tingling in both hands?" in page and b"retrieved live" in page


# ---------------------------------------------------------------- chat hardening
def test_chat_ai_values_are_normalised_to_allowed_options(app, monkeypatch):
    from app.services import gemini_config, symptom_chat_service as chat

    class Models:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text='{"reply": "ok", "assessment_ready": true, "emergency_warning": false, '
                                        '"collected_data": {"onset": "today", "severity": "EXTREME", '
                                        '"progression": "getting worse", "experienced_before": "no", "evil": "x"}}')
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(gemini_config, "get_client", lambda: SimpleNamespace(models=Models()))
    out = chat.generate_chat_reply([{"role": "user", "content": "head hurts"}])
    assert out["collected_data"] == {"onset": "Today", "severity": "", "progression": "Getting worse",
                                     "experienced_before": "No"}


def test_chat_fallback_points_to_form_after_four_messages():
    from app.services.symptom_chat_service import fallback_chat_reply
    convo = [{"role": "user", "content": "it hurts"}, {"role": "assistant", "content": "?"}] * 4
    assert "Quick form" in fallback_chat_reply(convo)["reply"]


# ---------------------------------------------------------------- platform / security
def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True}


def test_html_pages_send_strict_csp(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "script-src 'self';" in csp and "unsafe-eval" not in csp and "'unsafe-inline'" not in csp.split("style-src")[0]
    assert "object-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert "https://" not in csp            # every asset is self-hosted
    # never on plain-HTTP servers: browsers (e.g. Safari) would request every asset over https and fail
    assert "upgrade-insecure-requests" not in csp


def test_audit_ip_cannot_be_spoofed(app, client, patient):
    client.post("/login", data={"email": patient.email, "password": "wrong"}, headers={"X-Forwarded-For": "6.6.6.6"})
    entry = AuditLog.query.filter_by(action="auth.login_failed").one()
    assert entry.ip_address != "6.6.6.6"


def test_templates_have_no_inline_scripts():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "templates"
    for f in root.rglob("*.html"):
        text = f.read_text()
        assert "<script>" not in text and "onclick=" not in text, f


# ---------------------------------------------------------------- public pages, consent, assets
@pytest.mark.parametrize("path,text", [
    ("/terms", b"Terms of Service"), ("/privacy", b"Privacy Policy"), ("/cookies", b"Cookie Policy"),
    ("/medical-disclaimer", b"Medical disclaimer"), ("/accessibility", b"Accessibility statement"),
    ("/security", b"Report a vulnerability"), ("/docs", b"Technical documentation"),
])
def test_legal_and_trust_pages(client, path, text):
    r = client.get(path)
    assert r.status_code == 200 and text in r.data and b"developer@healthbridge.com" in r.data


def test_privacy_policy_lists_every_outside_service(client):
    page = client.get("/privacy").data
    for provider in (b"Supabase", b"Gemini", b"MedlinePlus", b"speech service"):
        assert provider in page


def test_robots_sitemap_security_txt(client):
    assert b"Disallow: /reports" in client.get("/robots.txt").data
    assert b"<loc>http://localhost/privacy</loc>" in client.get("/sitemap.xml").data
    assert b"Contact: mailto:" in client.get("/.well-known/security.txt").data


def test_cookie_notice_and_single_css_bundle(client):
    import re
    page = client.get("/").data.decode()
    assert 'id="cookieBanner"' in page and "No tracking or advertising" in page
    client.set_cookie("hb_consent", "essential")
    assert 'id="cookieBanner"' not in client.get("/").data.decode()      # never rendered once acknowledged
    css = re.search(r'href="(/assets/app\.[0-9a-f]+\.css)"', page).group(1)
    r = client.get(css)
    assert r.status_code == 200 and r.mimetype == "text/css" and "immutable" in r.headers["Cache-Control"]
    assert b"Atkinson Next" in r.data and b"bootstrap-icons" in r.data and b'url("../fonts/' not in r.data
    js = re.search(r'src="(/static/js/app\.js\?v=[0-9a-f]+)"', page).group(1)
    assert "immutable" in client.get(js).headers["Cache-Control"]


def test_voice_sos_only_for_patients(app, client, pclient, admin):
    assert b"voice_sos.js" in pclient.get("/dashboard").data and b'id="sosOverlay"' in pclient.get("/dashboard").data
    ac = app.test_client(); login(ac, admin.email)
    assert b"voice_sos.js" not in ac.get("/admin/").data


def test_vercel_limits_upload_size(monkeypatch):
    import config
    monkeypatch.setattr(config, "ON_VERCEL", True)
    for attr in ("SQLALCHEMY_DATABASE_URI", "MAX_UPLOAD_MB", "MAX_CONTENT_LENGTH", "TRUST_PROXY", "SQLALCHEMY_ENGINE_OPTIONS", "SECRET_KEY"):
        monkeypatch.setattr(config.DevelopmentConfig, attr, getattr(config.DevelopmentConfig, attr))  # restored after the test
    monkeypatch.setattr(config.DevelopmentConfig, "SQLALCHEMY_DATABASE_URI", "postgresql://u:p@h/db")
    cfg = config.get_config("development")
    assert cfg.MAX_UPLOAD_MB <= 4 and cfg.MAX_CONTENT_LENGTH < 4.5 * 1024 * 1024 and cfg.TRUST_PROXY
    assert cfg.SQLALCHEMY_ENGINE_OPTIONS["connect_args"] == {"prepare_threshold": None}
    assert cfg.SQLALCHEMY_DATABASE_URI.startswith("postgresql+psycopg://")


def test_tfidf_port_finds_misspelled_symptoms():
    from app.services.text_similarity import CharTfidf
    t = CharTfidf(["headache", "fever", "chest pain", "shortness of breath"])
    assert t.best("headach")[0] == 0 and t.best("chest pian")[0] == 2 and t.best("headach")[1] > 0.6



# ---------------------------------------------------------------- reverse proxy (Railway / Vercel)
@pytest.mark.parametrize("env,expected", [
    ({}, False),                                          # running directly: never trust forwarded headers
    ({"RAILWAY_ENVIRONMENT": "production"}, True),        # Railway: trusted automatically
    ({"VERCEL": "1"}, True),
    ({"RAILWAY_ENVIRONMENT": "production", "TRUST_PROXY": "false"}, False),   # explicit setting wins
    ({"TRUST_PROXY": "true"}, True),
])
def test_trust_proxy_auto_detection(monkeypatch, env, expected):
    import importlib
    import config
    for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN", "VERCEL", "RENDER", "TRUST_PROXY"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    importlib.reload(config)
    try:
        assert config.Config.TRUST_PROXY is expected
    finally:
        for k in env:
            monkeypatch.delenv(k, raising=False)
        importlib.reload(config)


def test_behind_proxy_sees_real_client_ip_and_https(app, patient):
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    c = app.test_client()
    hdrs = {"X-Forwarded-For": "49.37.160.241", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "healthbridge.example"}
    c.post("/login", data={"email": patient.email, "password": "wrong"}, headers=hdrs, environ_base={"REMOTE_ADDR": "100.64.0.18"})
    assert AuditLog.query.filter_by(action="auth.login_failed").one().ip_address == "49.37.160.241"
    assert b"<loc>https://healthbridge.example/privacy</loc>" in c.get("/sitemap.xml", headers=hdrs).data


def test_production_metadata_always_uses_https(app, client):
    app.config["FORCE_HTTPS"] = True
    body = client.get("/.well-known/security.txt", base_url="https://site.example").data
    assert b"Policy: https://" in body



def test_railway_two_proxy_chain_gives_real_client_and_blocks_spoofing(app, patient):
    """Mirrors the live Railway deployment: X-Forwarded-For = "<client>, <edge>"."""
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=2, x_proto=1, x_host=1)
    c = app.test_client()
    base = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "healthbridge.example"}
    c.post("/login", data={"email": patient.email, "password": "x"}, environ_base={"REMOTE_ADDR": "100.64.0.18"},
           headers={**base, "X-Forwarded-For": "49.37.160.241, 152.233.15.123"})
    c.post("/login", data={"email": patient.email, "password": "x"}, environ_base={"REMOTE_ADDR": "100.64.0.18"},
           headers={**base, "X-Forwarded-For": "6.6.6.6, 49.37.160.241, 152.233.15.123"})          # forged first entry
    ips = [a.ip_address for a in AuditLog.query.filter_by(action="auth.login_failed").order_by(AuditLog.id)]
    assert ips == ["49.37.160.241", "49.37.160.241"]


def test_railway_defaults_to_two_hops(monkeypatch):
    import importlib
    import config
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.delenv("TRUST_PROXY_HOPS", raising=False)
    importlib.reload(config)
    try:
        assert config.Config.TRUST_PROXY is True and config.Config.TRUST_PROXY_HOPS == 2
    finally:
        monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
        importlib.reload(config)
