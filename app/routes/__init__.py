from .admin import bp as admin_bp
from .appointments import bp as appointments_bp
from .auth import bp as auth_bp
from .dashboard import bp as dashboard_bp
from .doctor_portal import bp as doctor_portal_bp
from .doctors import bp as doctors_bp
from .emergency import bp as emergency_bp
from .health import bp as health_bp
from .history import bp as history_bp
from .hospital_portal import bp as hospital_portal_bp
from .main import bp as main_bp
from .medications import bp as medications_bp
from .profile import bp as profile_bp
from .reports import bp as reports_bp
from .settings import bp as settings_bp
from .symptoms import bp as symptoms_bp

ALL_BLUEPRINTS = [main_bp, auth_bp, dashboard_bp, profile_bp, symptoms_bp, reports_bp, doctors_bp,
                  appointments_bp, medications_bp, health_bp, history_bp, emergency_bp, doctor_portal_bp,
                  admin_bp, hospital_portal_bp, settings_bp]
