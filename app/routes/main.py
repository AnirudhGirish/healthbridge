from flask import Blueprint, Response, current_app, redirect, render_template, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Notification

bp = Blueprint("main", __name__)

HOME_BY_ROLE = {"patient": "dashboard.index", "doctor": "doctor_portal.index", "admin": "admin.index", "hospital": "hospital_portal.index"}


def home_url(user):
    return url_for(HOME_BY_ROLE.get(user.role, "dashboard.index"))


@bp.route("/")
def index():
    return render_template("landing.html")


# ---- legal & trust pages (public) --------------------------------------------
LEGAL_PAGES = {
    "terms": "legal/terms.html", "privacy": "legal/privacy.html", "cookies": "legal/cookies.html",
    "disclaimer": "legal/disclaimer.html", "accessibility": "legal/accessibility.html",
    "security": "legal/security.html", "docs": "legal/docs.html",
}


def _legal(name):
    return render_template(LEGAL_PAGES[name], page=name)


@bp.route("/terms")
def terms():
    return _legal("terms")


@bp.route("/privacy")
def privacy():
    return _legal("privacy")


@bp.route("/cookies")
def cookies():
    return _legal("cookies")


@bp.route("/medical-disclaimer")
def disclaimer():
    return _legal("disclaimer")


@bp.route("/accessibility")
def accessibility():
    return _legal("accessibility")


@bp.route("/security")
def security():
    return _legal("security")


@bp.route("/docs")
def docs():
    return _legal("docs")


@bp.route("/robots.txt")
def robots():
    body = "User-agent: *\nAllow: /\nDisallow: /dashboard\nDisallow: /reports\nDisallow: /admin\nDisallow: /hospital\n" \
           "Disallow: /doctor\nDisallow: /settings\n" f"Sitemap: {url_for('main.sitemap', _external=True)}\n"
    return Response(body, mimetype="text/plain")


@bp.route("/sitemap.xml")
def sitemap():
    urls = [url_for(e, _external=True) for e in ("main.index", "auth.register", "auth.login", "main.docs", "main.terms",
                                                   "main.privacy", "main.cookies", "main.disclaimer", "main.accessibility",
                                                   "main.security")]
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + \
          "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"
    return Response(xml, mimetype="application/xml")


@bp.route("/.well-known/security.txt")
def security_txt():
    body = (f"Contact: mailto:{current_app.config['CONTACT_EMAIL']}\n"
            f"Policy: {url_for('main.security', _external=True)}\n"
            "Preferred-Languages: en\nExpires: 2027-11-28T00:00:00.000Z\n")
    return Response(body, mimetype="text/plain")


@bp.route("/home")
@login_required
def home():
    return redirect(home_url(current_user))


@bp.route("/notifications")
@login_required
def notifications():
    items = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(100).all()
    return render_template("notifications.html", items=items)


@bp.route("/notifications/read", methods=["POST"])
@login_required
def notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(url_for("main.notifications"))
