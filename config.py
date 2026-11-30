"""HealthBridge configuration. All secrets come from environment variables (.env)."""
import os
import secrets
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


ON_VERCEL = bool(os.environ.get("VERCEL"))


ON_PROXY_PLATFORM = any(os.environ.get(v) for v in ("RAILWAY_ENVIRONMENT", "RAILWAY_PUBLIC_DOMAIN", "VERCEL", "RENDER"))


def _trust_proxy():
    value = (os.environ.get("TRUST_PROXY") or "auto").strip().lower()
    if value in ("auto", ""):
        return ON_PROXY_PLATFORM
    return value in ("1", "true", "yes", "on")


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Config:
    ENV_NAME = "development"
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}

    # Uploads (stored outside the static folder, never served directly)
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(BASE_DIR, "private_uploads"))
    MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))
    MAX_CONTENT_LENGTH = (MAX_UPLOAD_MB + 1) * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}

    # Document storage: auto | supabase | local (see app/services/storage_service.py)
    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "auto")
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
    SUPABASE_SECRET_KEY = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "medical-reports")

    # Reverse proxy (Railway, nginx): trust ONE hop of X-Forwarded-* headers. Leave off when the
    # app is reachable directly, otherwise clients could spoof their IP address.
    # "auto" (default): trust when running on a platform whose edge proxy every request passes through
    # (Railway, Vercel, Render); "true"/"false" force it. Number of proxy hops: TRUST_PROXY_HOPS (default 1).
    TRUST_PROXY = _trust_proxy()
    # Railway puts two proxies in front of the app (X-Forwarded-For: "<client>, <Railway edge>"), so the
    # client is two entries from the end; measured on the live deployment. Fewer entries than hops makes
    # Werkzeug keep the proxy's own address, so a larger value can never let a client spoof its IP.
    TRUST_PROXY_HOPS = max(1, int(os.environ.get("TRUST_PROXY_HOPS") or (2 if os.environ.get("RAILWAY_ENVIRONMENT") else 1)))

    # Live medical reference retrieval (MedlinePlus, US National Library of Medicine - free, no key)
    MEDLINEPLUS_ENABLED = _bool("MEDLINEPLUS_ENABLED", True)

    # OCR
    TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "")
    OCR_LANG = os.environ.get("OCR_LANG", "eng")
    OCR_MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "15"))
    OCR_LOW_CONFIDENCE = int(os.environ.get("OCR_LOW_CONFIDENCE", "60"))
    # auto: Tesseract when installed, else Gemini vision | tesseract | ai
    OCR_ENGINE = os.environ.get("OCR_ENGINE", "auto")
    # Ask Gemini to read a scan too when Tesseract's average confidence is below this (0-100)
    AI_AUTO_READ = _bool("AI_AUTO_READ", True)
    AI_ESCALATE_CONFIDENCE = int(os.environ.get("AI_ESCALATE_CONFIDENCE", "80"))

    # Sessions / cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=30)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)
    WTF_CSRF_TIME_LIMIT = 3600 * 8

    # Rate limiting
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_DEFAULT = "300 per hour"
    RATELIMIT_HEADERS_ENABLED = True

    # Optional e-mail (password reset + e-mail reminders only work when configured)
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USE_TLS = _bool("MAIL_USE_TLS", True)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_FROM = os.environ.get("MAIL_FROM", "")

    # Contact address shown in the Terms, Privacy Policy and footer. Use a mailbox you control.
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "developer@healthbridge.com")
    LEGAL_UPDATED = "28 November 2026"   # bump TERMS_VERSION too when the Terms change materially
    TERMS_VERSION = "2026-11-28"
    COMPRESS_MIMETYPES = ["text/html", "text/css", "application/javascript", "text/javascript", "application/json", "image/svg+xml"]
    COMPRESS_MIN_SIZE = 600
    SEND_FILE_MAX_AGE_DEFAULT = 3600

    APPOINTMENT_BOOKING_WINDOW_DAYS = 30
    APP_TIMEZONE = os.environ.get("APP_TIMEZONE", "Asia/Kolkata")
    SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "")
    EMERGENCY_NUMBER = "112"
    # Nearest-hospital SOS: if nobody accepts within this many seconds, alert the next nearest hospital
    SOS_ESCALATE_SECONDS = int(os.environ.get("SOS_ESCALATE_SECONDS", "120"))

    @classmethod
    def mail_configured(cls):
        return bool(cls.MAIL_SERVER and cls.MAIL_FROM)


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    ENV_NAME = "production"
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"
    FORCE_HTTPS = True


class TestingConfig(Config):
    ENV_NAME = "testing"
    TESTING = True
    SECRET_KEY = "test-only-secret"
    # A *separate* database. Set TEST_DATABASE_URL to a dedicated PostgreSQL database
    # (e.g. healthbridge_test); otherwise an in-memory SQLite database is used.
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    MAIL_SERVER = ""
    STORAGE_BACKEND = "local"      # tests never touch Supabase Storage
    MEDLINEPLUS_ENABLED = False    # tests never call the live web service (they mock it)
    TRUST_PROXY = False


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
}


def get_config(name=None):
    name = name or os.environ.get("FLASK_ENV") or os.environ.get("APP_ENV") or "development"
    cfg = config_by_name.get(name, DevelopmentConfig)
    if name != "testing":
        if not cfg.SQLALCHEMY_DATABASE_URI:
            raise RuntimeError(
                "DATABASE_URL is not set. Copy .env.example to .env and paste your Supabase (PostgreSQL) connection string."
            )
        if not cfg.SECRET_KEY:
            if name == "production":
                raise RuntimeError("SECRET_KEY must be set in production.")
            cfg.SECRET_KEY = secrets.token_hex(32)  # dev only: sessions reset on restart
        if name == "production" and len(cfg.SECRET_KEY) < 32:
            raise RuntimeError("SECRET_KEY must be at least 32 characters in production.")
        url = cfg.SQLALCHEMY_DATABASE_URI
        if url.startswith("postgres://") or url.startswith("postgresql://"):
            # Railway/Heroku style URLs -> use the psycopg 3 driver that is installed
            cfg.SQLALCHEMY_DATABASE_URI = "postgresql+psycopg://" + url.split("://", 1)[1]
        if cfg.SQLALCHEMY_DATABASE_URI.startswith("postgresql"):
            # No server-side prepared statements: required by Supabase's transaction pooler (port 6543,
            # recommended for serverless) and harmless with the session pooler.
            cfg.SQLALCHEMY_ENGINE_OPTIONS = dict(cfg.SQLALCHEMY_ENGINE_OPTIONS, connect_args={"prepare_threshold": None})
    if ON_VERCEL:
        # Vercel rejects request bodies over 4.5 MB, runs behind its own proxy, and many short-lived
        # instances share the database: keep uploads under the limit and the pool small.
        cfg.MAX_UPLOAD_MB = min(cfg.MAX_UPLOAD_MB, 4)
        cfg.MAX_CONTENT_LENGTH = int(4.4 * 1024 * 1024)  # whole multipart body, under Vercel's 4.5 MB cap
        cfg.TRUST_PROXY = True
        cfg.SQLALCHEMY_ENGINE_OPTIONS = dict(cfg.SQLALCHEMY_ENGINE_OPTIONS, pool_size=2, max_overflow=3, pool_recycle=120)
    return cfg
