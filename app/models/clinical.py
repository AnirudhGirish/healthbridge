from ..extensions import db
from .base import LongText, TimestampMixin, utcnow

REPORT_CATEGORIES = ("Blood Test", "Urine Test", "Imaging", "Radiology", "Prescription", "Discharge Summary", "Other")
OCR_STATUSES = ("pending", "processing", "completed", "failed", "rejected")
RISK_LEVELS = ("Low", "Moderate", "High", "Urgent")
EMERGENCY_STATUSES = ("open", "acknowledged", "in_progress", "resolved", "cancelled")
FREQUENCIES = ("Once daily", "Twice daily", "Three times daily", "Every other day", "Weekly", "As needed")


class Medication(TimestampMixin, db.Model):
    __tablename__ = "medications"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    dosage = db.Column(db.String(100), nullable=False)  # entered by the user, never suggested by the app
    frequency = db.Column(db.String(50), nullable=False)
    reminder_time = db.Column(db.Time, nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    notes = db.Column(db.String(500))
    user = db.relationship("User", backref=db.backref("medications", cascade="all, delete-orphan"))
    activities = db.relationship("MedicationActivity", back_populates="medication", cascade="all, delete-orphan",
                                 order_by="MedicationActivity.recorded_at.desc()")

    def is_current(self, on):
        return self.start_date <= on and (self.end_date is None or self.end_date >= on)


class MedicationActivity(db.Model):
    __tablename__ = "medication_activities"
    id = db.Column(db.Integer, primary_key=True)
    medication_id = db.Column(db.Integer, db.ForeignKey("medications.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(10), nullable=False)  # taken | missed
    recorded_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    medication = db.relationship("Medication", back_populates="activities")


class HealthMeasurement(TimestampMixin, db.Model):
    __tablename__ = "health_measurements"
    __table_args__ = (db.Index("ix_hm_user_time", "user_id", "measured_at"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    measured_at = db.Column(db.DateTime, nullable=False)
    systolic = db.Column(db.SmallInteger)
    diastolic = db.Column(db.SmallInteger)
    glucose = db.Column(db.Numeric(6, 1))   # mg/dL
    weight = db.Column(db.Numeric(5, 1))    # kg
    heart_rate = db.Column(db.SmallInteger)  # bpm
    notes = db.Column(db.String(500))
    user = db.relationship("User", backref=db.backref("measurements", cascade="all, delete-orphan"))

    def summary(self):
        parts = []
        if self.systolic and self.diastolic:
            parts.append(f"BP {self.systolic}/{self.diastolic} mmHg")
        if self.glucose is not None:
            parts.append(f"Glucose {float(self.glucose):g} mg/dL")
        if self.weight is not None:
            parts.append(f"Weight {float(self.weight):g} kg")
        if self.heart_rate:
            parts.append(f"Heart rate {self.heart_rate} bpm")
        return " · ".join(parts)


class MedicalReport(TimestampMixin, db.Model):
    __tablename__ = "medical_reports"
    __table_args__ = (db.Index("ix_medical_reports_user_category", "user_id", "category"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(80), nullable=False, unique=True)
    mime_type = db.Column(db.String(50), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    category = db.Column(db.String(50), nullable=False, default="Other")
    category_confidence = db.Column(db.Float)          # auto-classification score, None when the user chose the category
    patient_name = db.Column(db.String(150))           # read from the document itself, never invented
    name_needs_review = db.Column(db.Boolean, nullable=False, default=False)
    page_count = db.Column(db.Integer)
    ocr_status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    ocr_method = db.Column(db.String(30))       # digital_text | ocr | mixed
    ocr_error = db.Column(db.String(500))
    mean_confidence = db.Column(db.Float)       # Tesseract word confidence 0-100 (None for digital text)
    low_confidence_words = db.Column(db.JSON)
    extracted_text = db.Column(LongText)
    corrected_text = db.Column(LongText)
    structured_data = db.Column(db.JSON, nullable=True)
    is_verified = db.Column(db.Boolean, nullable=False, default=False)
    processed_at = db.Column(db.DateTime)
    storage_backend = db.Column(db.String(20), nullable=False, default="local")  # local | supabase
    report_date = db.Column(db.Date)                   # parsed from the document, never guessed
    report_date_text = db.Column(db.String(60))        # the date exactly as printed
    ai_assisted = db.Column(db.Boolean, nullable=False, default=False)  # user opted in to AI reading
    review_notes = db.Column(db.JSON)                  # [str] what could not be read confidently
    user = db.relationship("User", backref=db.backref("reports", cascade="all, delete-orphan"))
    results = db.relationship("OCRExtractionResult", back_populates="report", cascade="all, delete-orphan",
                              order_by="OCRExtractionResult.position")

    @property
    def display_text(self):
        return self.corrected_text if self.corrected_text is not None else (self.extracted_text or "")


class OCRExtractionResult(TimestampMixin, db.Model):
    __tablename__ = "ocr_extraction_results"
    id = db.Column(db.Integer, primary_key=True)
    report_id = db.Column(db.Integer, db.ForeignKey("medical_reports.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    test_name = db.Column(db.String(150), nullable=False)
    value = db.Column(db.String(50), nullable=False)
    unit = db.Column(db.String(40))
    reference_range = db.Column(db.String(80))
    flag = db.Column(db.String(10))            # low | high | normal | abnormal | None (needs review)
    confidence = db.Column(db.Float)
    low_confidence = db.Column(db.Boolean, nullable=False, default=False)
    is_verified = db.Column(db.Boolean, nullable=False, default=False)
    user_corrected = db.Column(db.Boolean, nullable=False, default=False)
    review_reason = db.Column(db.String(200))  # why no status could be given / what to verify
    section = db.Column(db.String(30))         # Blood Test | Urine Test (combined lab reports)
    source = db.Column(db.String(10), nullable=False, default="ocr")  # ocr | ai | user
    report = db.relationship("MedicalReport", back_populates="results")


class SymptomAssessment(TimestampMixin, db.Model):
    __tablename__ = "symptom_assessments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    description = db.Column(db.Text, nullable=False)
    onset = db.Column(db.String(40))
    duration = db.Column(db.String(100))
    severity = db.Column(db.String(20))
    progression = db.Column(db.String(30))
    experienced_before = db.Column(db.String(10))
    conditions = db.Column(db.Text)
    medications = db.Column(db.Text)
    allergies = db.Column(db.Text)
    history = db.Column(db.Text)
    risk_level = db.Column(db.String(10), nullable=False, index=True)
    is_uncertain = db.Column(db.Boolean, nullable=False, default=False)
    recognized_symptoms = db.Column(db.JSON)   # [{id, label, matched_text}]
    negated_symptoms = db.Column(db.JSON)
    red_flags = db.Column(db.JSON)             # [{label, guidance, level}]
    risk_reasons = db.Column(db.JSON)
    recommendations = db.Column(db.JSON)
    engine_version = db.Column(db.String(20))
    ai_analysis = db.Column(db.JSON, nullable=True)
    user = db.relationship("User", backref=db.backref("assessments", cascade="all, delete-orphan"))
    results = db.relationship("AssessmentResult", back_populates="assessment", cascade="all, delete-orphan",
                              order_by="AssessmentResult.rank")


class AssessmentResult(db.Model):
    __tablename__ = "assessment_results"
    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("symptom_assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    rank = db.Column(db.SmallInteger, nullable=False)
    condition_name = db.Column(db.String(150), nullable=False)
    explanation = db.Column(db.Text)
    matched_symptoms = db.Column(db.JSON)
    caution = db.Column(db.Text)
    source = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    assessment = db.relationship("SymptomAssessment", back_populates="results")


class EmergencyRequest(TimestampMixin, db.Model):
    __tablename__ = "emergency_requests"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    latitude = db.Column(db.Numeric(9, 6))
    longitude = db.Column(db.Numeric(9, 6))
    accuracy_m = db.Column(db.Integer)
    manual_location = db.Column(db.String(400))
    location_source = db.Column(db.String(20), nullable=False, default="none")  # gps | manual | none
    message = db.Column(db.String(500))
    status = db.Column(db.String(20), nullable=False, default="open", index=True)
    info_snapshot = db.Column(db.JSON)   # what the user allowed to be shared, captured at request time
    admin_note = db.Column(db.String(500))
    assigned_hospital_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    assigned_at = db.Column(db.DateTime)
    hospital_note = db.Column(db.String(500))
    # Nearest-hospital routing: hospitals ranked by distance when the SOS was sent
    # ([{"hospital_id", "name", "distance_km" | None}]) and how many of them have been alerted so far.
    # An empty list means "no GPS location": every hospital is alerted at once.
    routing = db.Column(db.JSON)
    alert_level = db.Column(db.Integer, nullable=False, default=0)
    assigned_hospital = db.relationship("User", foreign_keys=[assigned_hospital_id])
    handled_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    user = db.relationship("User", foreign_keys=[user_id],
                           backref=db.backref("emergency_requests", cascade="all, delete-orphan"))
    handled_by = db.relationship("User", foreign_keys=[handled_by_id])

    @property
    def location_text(self):
        if self.location_source == "gps" and self.latitude is not None:
            return f"{float(self.latitude):.5f}, {float(self.longitude):.5f}"
        return self.manual_location or "Not provided"

    @property
    def map_url(self):
        if self.latitude is not None and self.longitude is not None:
            return f"https://www.openstreetmap.org/?mlat={self.latitude}&mlon={self.longitude}#map=16/{self.latitude}/{self.longitude}"
        return None
