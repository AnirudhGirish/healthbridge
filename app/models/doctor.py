from ..extensions import db
from .base import TimestampMixin

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
APPOINTMENT_STATUSES = ("pending", "confirmed", "rejected", "cancelled", "completed")
ACTIVE_APPOINTMENT_STATUSES = ("pending", "confirmed")


class Specialization(TimestampMixin, db.Model):
    __tablename__ = "specializations"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.String(300))
    doctors = db.relationship("Doctor", back_populates="specialization")


class Doctor(TimestampMixin, db.Model):
    __tablename__ = "doctors"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    specialization_id = db.Column(db.Integer, db.ForeignKey("specializations.id", ondelete="SET NULL"), index=True)
    qualifications = db.Column(db.String(255))
    experience_years = db.Column(db.Integer, nullable=False, default=0)
    consultation_fee = db.Column(db.Numeric(10, 2), nullable=False, default=0, index=True)
    location = db.Column(db.String(200))
    bio = db.Column(db.Text)
    profile_image = db.Column(db.String(300))
    is_listed = db.Column(db.Boolean, nullable=False, default=True)
    is_sample = db.Column(db.Boolean, nullable=False, default=False)  # clearly labelled demo record

    user = db.relationship("User", back_populates="doctor")
    specialization = db.relationship("Specialization", back_populates="doctors")
    availability = db.relationship("DoctorAvailability", back_populates="doctor", cascade="all, delete-orphan",
                                   order_by="DoctorAvailability.weekday, DoctorAvailability.start_time")
    appointments = db.relationship("Appointment", back_populates="doctor", cascade="all, delete-orphan")

    @property
    def name(self):
        return self.user.full_name

    @property
    def initials(self):
        parts = [p for p in self.user.full_name.replace("Dr.", "").split() if p]
        return "".join(p[0] for p in parts[:2]).upper()

    @property
    def available_weekdays(self):
        return sorted({a.weekday for a in self.availability if a.is_active})


class DoctorAvailability(TimestampMixin, db.Model):
    __tablename__ = "doctor_availability"
    __table_args__ = (db.UniqueConstraint("doctor_id", "weekday", "start_time", name="uq_availability_block"),)
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False, index=True)
    weekday = db.Column(db.SmallInteger, nullable=False)  # 0 = Monday
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    slot_minutes = db.Column(db.SmallInteger, nullable=False, default=30)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    doctor = db.relationship("Doctor", back_populates="availability")

    @property
    def weekday_name(self):
        return WEEKDAYS[self.weekday]


class Appointment(TimestampMixin, db.Model):
    __tablename__ = "appointments"
    __table_args__ = (db.Index("ix_appt_patient_date", "patient_id", "appt_date"),
                      db.Index("ix_appt_doctor_date", "doctor_id", "appt_date"))
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    doctor_id = db.Column(db.Integer, db.ForeignKey("doctors.id", ondelete="CASCADE"), nullable=False)
    appt_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    reason = db.Column(db.String(500))
    doctor_note = db.Column(db.String(500))
    # "<doctor>:<date>:<time>" while the booking holds the slot, NULL once it is
    # cancelled / rejected. The UNIQUE index makes double-booking impossible even
    # when two requests arrive at the same instant (PostgreSQL allows many NULLs in a UNIQUE column).
    slot_key = db.Column(db.String(60), unique=True)

    patient = db.relationship("User", backref=db.backref("appointments", cascade="all, delete-orphan"))
    doctor = db.relationship("Doctor", back_populates="appointments")

    @staticmethod
    def make_slot_key(doctor_id, appt_date, start_time):
        return f"{doctor_id}:{appt_date.isoformat()}:{start_time.strftime('%H:%M')}"

    @property
    def is_active(self):
        return self.status in ACTIVE_APPOINTMENT_STATUSES
