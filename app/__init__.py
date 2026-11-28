"""HealthBridge application factory."""
import os

from flask import Flask, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import CSRFError

from config import get_config
from .extensions import csrf, db, limiter, login_manager, migrate
from .utils.timeutil import local_now, local_today, to_local


# Every asset is self-hosted, so the policy allows only this origin. Inline style attributes
# are allowed (Bootstrap components set them); inline scripts are not.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
       "img-src 'self' data:; connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")
# Only when the site really is served over HTTPS: on plain-HTTP development servers this directive makes
# browsers such as Safari request every asset over https:// and the page loads without styles or scripts.
CSP_HTTPS = CSP + "; upgrade-insecure-requests"


def _asset_versions(app):
    """asset('css/style.css') -> /static/css/style.css?v=<content hash>, cached per process.
    Lets static files be cached for a year: a changed file gets a new URL."""
    import hashlib
    from functools import lru_cache

    @lru_cache(maxsize=256)
    def version(filename):
        try:
            with open(os.path.join(app.static_folder, filename), "rb") as fh:
                return hashlib.sha256(fh.read()).hexdigest()[:10]
        except OSError:
            return "0"

    def asset(filename):
        return url_for("static", filename=filename, v=version(filename))
    return asset


def _css_bundle(app):
    """Bootstrap + Bootstrap Icons + HealthBridge styles served as ONE stylesheet, so pages need a
    single render-blocking request. Rebuilt when a source file changes (development) and cached
    immutably under a content-hash URL."""
    import hashlib

    sources = [("vendor/bootstrap/bootstrap.min.css", None),
               ("vendor/bootstrap-icons/bootstrap-icons.min.css", ('url("fonts/', 'url("/static/vendor/bootstrap-icons/fonts/')),
               ("css/style.css", ('url("../fonts/', 'url("/static/fonts/'))]
    state = {"key": None, "css": b"", "hash": ""}

    def build():
        paths = [os.path.join(app.static_folder, f) for f, _ in sources]
        key = tuple(os.path.getmtime(p) for p in paths)
        if key != state["key"]:
            parts = []
            for (f, rewrite), path in zip(sources, paths):
                with open(path, encoding="utf-8") as fh:
                    css = fh.read()
                if rewrite:
                    css = css.replace(*rewrite)
                parts.append(f"/* {f} */\n" + css.replace("/*# sourceMappingURL=bootstrap.min.css.map */", ""))
            state["css"] = "\n".join(parts).encode()
            state["hash"] = hashlib.sha256(state["css"]).hexdigest()[:12]
            state["key"] = key
        return state

    @app.route("/assets/app.<digest>.css")
    def css_bundle(digest):
        b = build()
        resp = app.response_class(b["css"], mimetype="text/css")
        if digest == b["hash"]:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    return lambda: url_for("css_bundle", digest=build()["hash"])


def create_app(config_name=None):
    app = Flask(__name__)
    app.config.from_object(get_config(config_name))
    try:  # read-only filesystems (Vercel) only allow /tmp; files go to Supabase Storage there anyway
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    except OSError:
        app.config["UPLOAD_FOLDER"] = "/tmp/healthbridge-uploads"
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    if app.config.get("TRUST_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        # client IP: X-Forwarded-For gains one entry per proxy; scheme and host are set once by the edge
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=app.config.get("TRUST_PROXY_HOPS", 1), x_proto=1, x_host=1)

    db.init_app(app)
    from .extensions import compress
    compress.init_app(app)
    app.jinja_env.globals["asset"] = _asset_versions(app)
    app.jinja_env.globals["css_bundle"] = _css_bundle(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    from . import models  # noqa: F401  (register models)
    from .models import Notification, User

    @login_manager.user_loader
    def load_user(user_id):
        user = db.session.get(User, int(user_id))
        return user if user and user.is_active else None

    from .routes import ALL_BLUEPRINTS
    for bp in ALL_BLUEPRINTS:
        app.register_blueprint(bp)

    from .cli import register_cli
    register_cli(app)

    with app.app_context():
        from .services import storage_service
        if app.config["ENV_NAME"] == "production" and storage_service.active_backend() == "local":
            app.logger.warning("Uploaded reports are stored on local disk. On Railway and similar hosts this disk is "
                               "wiped on redeploy - set SUPABASE_URL and SUPABASE_SECRET_KEY.")

    @app.route("/healthz")
    def healthz():
        """Liveness/readiness probe for the hosting platform (no data, no auth)."""
        try:
            db.session.execute(db.text("SELECT 1"))
            return jsonify(ok=True), 200
        except Exception:  # noqa: BLE001
            db.session.rollback()
            return jsonify(ok=False), 503

    def wants_json():
        return request.path.startswith("/api/") or "/api/" in request.path or \
            request.headers.get("X-Requested-With") == "XMLHttpRequest"

    @login_manager.unauthorized_handler
    def unauthorized():
        if wants_json():
            return jsonify(ok=False, error="Authentication required."), 401
        flash("Please log in to continue.", "warning")
        return redirect(url_for("auth.login", next=request.full_path if request.method == "GET" else None))

    @app.context_processor
    def inject_globals():
        unread = 0
        if current_user.is_authenticated:
            unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
        return dict(unread_notifications=unread, today=local_today(), now=local_now(),
                    mail_configured=app.config["MAIL_SERVER"] != "" and app.config["MAIL_FROM"] != "",
                    emergency_number=app.config["EMERGENCY_NUMBER"], contact_email=app.config["CONTACT_EMAIL"],
                    legal_updated=app.config["LEGAL_UPDATED"])

    @app.template_filter("dt")
    def fmt_dt(value, fmt="%d %b %Y, %I:%M %p"):
        """Stored UTC timestamp -> local display time."""
        return to_local(value).strftime(fmt) if value else "—"

    @app.template_filter("ldt")
    def fmt_ldt(value, fmt="%d %b %Y, %I:%M %p"):
        """Value already entered in local time (e.g. a measurement time)."""
        return value.strftime(fmt) if value else "—"

    @app.template_filter("d")
    def fmt_d(value, fmt="%d %b %Y"):
        return value.strftime(fmt) if value else "—"

    @app.template_filter("t")
    def fmt_t(value):
        return value.strftime("%I:%M %p").lstrip("0") if value else "—"

    @app.before_request
    def force_https():
        if request.path == "/healthz":
            return None  # platform health checks use plain HTTP inside the network
        if app.config.get("FORCE_HTTPS") and not request.is_secure \
                and request.headers.get("X-Forwarded-Proto", "http") != "https":
            return redirect(request.url.replace("http://", "https://", 1), code=301)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "geolocation=(self), microphone=(self), camera=(), payment=()")
        if resp.mimetype == "text/html":
            resp.headers.setdefault("Content-Security-Policy", CSP_HTTPS if app.config.get("FORCE_HTTPS") else CSP)
        if app.config.get("FORCE_HTTPS"):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith("/static/") and request.args.get("v"):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif current_user.is_authenticated:
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    def error_page(code, title, message):
        if wants_json():
            return jsonify(ok=False, error=message), code
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(400)
    def e400(e):
        return error_page(400, "Bad request", "The request could not be understood.")

    @app.errorhandler(CSRFError)
    def ecsrf(e):
        return error_page(400, "Session expired", "Your form session expired or was invalid. Please go back, refresh and try again.")

    @app.errorhandler(403)
    def e403(e):
        return error_page(403, "Access denied", "You do not have permission to view this page.")

    @app.errorhandler(404)
    def e404(e):
        return error_page(404, "Not found", "The page or record you requested does not exist.")

    @app.errorhandler(413)
    def e413(e):
        return error_page(413, "File too large", f"Files must be {app.config['MAX_UPLOAD_MB']} MB or smaller.")

    @app.errorhandler(429)
    def e429(e):
        return error_page(429, "Too many requests", "You are doing that too often. Please wait a moment and try again.")

    @app.errorhandler(500)
    def e500(e):
        db.session.rollback()
        app.logger.exception("Unhandled server error")
        return error_page(500, "Something went wrong", "An unexpected error occurred. Please try again.")

    return app
