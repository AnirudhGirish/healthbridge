from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from flask import abort, current_app
from flask_login import current_user

from ..extensions import db


def app_tz():
    try:
        return ZoneInfo(current_app.config.get("APP_TIMEZONE", "Asia/Kolkata"))
    except Exception:  # noqa: BLE001
        return timezone.utc


def to_local(dt_utc):
    """Naive UTC datetime -> naive local datetime in APP_TIMEZONE."""
    if dt_utc is None:
        return None
    return dt_utc.replace(tzinfo=timezone.utc).astimezone(app_tz()).replace(tzinfo=None)


def local_now():
    return datetime.now(app_tz()).replace(tzinfo=None)


def local_today():
    return local_now().date()


def get_owned(model, record_id, owner_field="user_id"):
    """Fetch a record that belongs to the logged-in user, else 404 (never reveals other users' rows)."""
    obj = db.session.get(model, record_id)
    if obj is None or getattr(obj, owner_field) != current_user.id:
        abort(404)
    return obj
