from functools import wraps

from flask import abort
from flask_login import current_user, login_required


def roles_required(*roles):
    """Server-side role check. Unauthenticated -> login, wrong role -> 403."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


patient_required = roles_required("patient")
doctor_required = roles_required("doctor")
admin_required = roles_required("admin")
hospital_required = roles_required("hospital")
