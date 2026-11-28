from datetime import date

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from .base import TimestampMixin

ROLES = ("patient", "doctor", "hospital", "admin")
BLOOD_GROUPS = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(190), nullable=False, unique=True, index=True)
    phone = db.Column(db.String(20), nullable=False)
    date_of_birth = db.Column(db.Date)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="patient", index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    last_login_at = db.Column(db.DateTime)
    # consent recorded at registration (DPDP Act 2023): which Terms version, and explicit health-data consent
    terms_accepted_at = db.Column(db.DateTime)
    terms_version = db.Column(db.String(20))
    health_consent_at = db.Column(db.DateTime)

    profile = db.relationship("UserProfile", back_populates="user", uselist=False, cascade="all, delete-orphan")
    medical_background = db.relationship("MedicalBackground", back_populates="user", uselist=False, cascade="all, delete-orphan")
    emergency_contact = db.relationship("EmergencyContact", back_populates="user", uselist=False, cascade="all, delete-orphan")
    doctor = db.relationship("Doctor", back_populates="user", uselist=False, cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)  # scrypt, salted

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def age(self):
        if not self.date_of_birth:
            return None
        t = date.today()
        b = self.date_of_birth
        return t.year - b.year - ((t.month, t.day) < (b.month, b.day))

    @property
    def first_name(self):
        """First given name, skipping titles such as "Dr." or "Mrs."."""
        titles = {"dr", "dr.", "mr", "mr.", "mrs", "mrs.", "ms", "ms.", "miss", "prof", "prof.", "shri", "smt", "smt."}
        parts = [p for p in (self.full_name or "").split() if p.lower() not in titles]
        return parts[0] if parts else (self.full_name or "").strip()

    def ensure_related(self):
        """Create the 1:1 profile rows on demand."""
        if not self.profile:
            self.profile = UserProfile()
        if not self.medical_background:
            self.medical_background = MedicalBackground()
        if not self.emergency_contact:
            self.emergency_contact = EmergencyContact()
        return self

    def profile_completion(self):
        self.ensure_related()
        mb, ec, p = self.medical_background, self.emergency_contact, self.profile
        fields = [self.full_name, self.phone, self.date_of_birth, p.gender, p.address, mb.blood_group,
                  mb.conditions, mb.allergies, mb.current_medications, mb.medical_history, ec.name, ec.phone]
        return round(100 * sum(1 for f in fields if f) / len(fields))


class UserProfile(TimestampMixin, db.Model):
    __tablename__ = "user_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    gender = db.Column(db.String(30))
    address = db.Column(db.String(400))
    # notification preferences
    notify_medication = db.Column(db.Boolean, nullable=False, default=True)
    notify_appointments = db.Column(db.Boolean, nullable=False, default=True)
    notify_email = db.Column(db.Boolean, nullable=False, default=False)
    # privacy
    share_medical_in_emergency = db.Column(db.Boolean, nullable=False, default=True)
    share_phone_with_doctors = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User", back_populates="profile")


class MedicalBackground(TimestampMixin, db.Model):
    __tablename__ = "medical_backgrounds"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    blood_group = db.Column(db.String(5))
    conditions = db.Column(db.Text)
    allergies = db.Column(db.Text)
    current_medications = db.Column(db.Text)
    medical_history = db.Column(db.Text)
    user = db.relationship("User", back_populates="medical_background")


class EmergencyContact(TimestampMixin, db.Model):
    __tablename__ = "emergency_contacts"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    name = db.Column(db.String(120))
    phone = db.Column(db.String(20))
    relationship = db.Column(db.String(60))
    user = db.relationship("User", back_populates="emergency_contact")
