from datetime import datetime, timezone

from ..extensions import db


def utcnow():
    """Naive UTC timestamp (stored in TIMESTAMP WITHOUT TIME ZONE columns)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


LongText = db.Text  # PostgreSQL TEXT is unbounded


class TimestampMixin:
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
