from flask import has_request_context, request
from flask_login import current_user

from ..extensions import db
from ..models import AuditLog, Notification


def audit(action, entity_type=None, entity_id=None, details=None, user_id=None, commit=False):
    """Record an important action. Never put medical content or secrets in `details`."""
    ip = None
    if has_request_context():
        # remote_addr is the real client when TRUST_PROXY is on (ProxyFix), and is never
        # taken from a client-supplied header otherwise - so it cannot be spoofed.
        ip = (request.remote_addr or "")[:45] or None
        if user_id is None and current_user.is_authenticated:
            user_id = current_user.id
    db.session.add(AuditLog(user_id=user_id, action=action, entity_type=entity_type, entity_id=entity_id,
                            ip_address=ip, details=(details or "")[:500] or None))
    if commit:
        db.session.commit()


def notify(user_id, title, message=None, link=None, category="general"):
    db.session.add(Notification(user_id=user_id, title=title[:150], message=(message or "")[:500] or None,
                                link=link, category=category))
