"""Symptom dataset and medical-reference models.

The bundled CSV (app/data/datasets/medical_symptoms_cleaned.csv) is an
*import source only*: `flask --app run import-symptom-dataset` loads it into
these tables once, and every service reads from the database afterwards.

Structure preserved from the dataset: each CSV row is one observation of a
disease together with the set of symptoms present in that observation.
Deduplication happens on two levels - symptoms and diseases by unique name,
observations by a fingerprint of their exact symptom set.
"""
from .base import TimestampMixin, utcnow
from ..extensions import db


class Symptom(TimestampMixin, db.Model):
    __tablename__ = "symptoms"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False, unique=True, index=True)


class Disease(TimestampMixin, db.Model):
    __tablename__ = "diseases"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False, unique=True, index=True)


class DatasetRecord(db.Model):
    """One imported observation: a disease plus its exact set of symptoms."""
    __tablename__ = "dataset_records"
    id = db.Column(db.Integer, primary_key=True)
    disease_id = db.Column(db.Integer, db.ForeignKey("diseases.id", ondelete="CASCADE"), nullable=False, index=True)
    fingerprint = db.Column(db.String(64), nullable=False, unique=True)

    disease = db.relationship("Disease", backref=db.backref("records", cascade="all, delete-orphan", lazy="dynamic"))
    symptoms = db.relationship("Symptom", secondary="dataset_record_symptoms", lazy="selectin")

    def recalculate_fingerprint(self):
        import hashlib
        ids = ",".join(str(s.id) for s in sorted(self.symptoms, key=lambda s: s.id))
        self.fingerprint = hashlib.sha1(f"{self.disease_id}:{ids}".encode()).hexdigest()


class DatasetRecordSymptom(db.Model):
    __tablename__ = "dataset_record_symptoms"
    record_id = db.Column(db.Integer, db.ForeignKey("dataset_records.id", ondelete="CASCADE"), primary_key=True)
    symptom_id = db.Column(db.Integer, db.ForeignKey("symptoms.id", ondelete="CASCADE"), primary_key=True)


class MedicalReference(TimestampMixin, db.Model):
    """Cached medical reference retrieved for a symptom or term.

    payload holds the structured reference text; sources holds the citations
    ([{title, url}]) that were returned with it. Only the medical TERM is ever
    sent to the retrieval provider - never the patient's own description.
    """
    __tablename__ = "medical_references"
    id = db.Column(db.Integer, primary_key=True)
    term = db.Column(db.String(200), nullable=False, unique=True, index=True)
    payload = db.Column(db.JSON, nullable=False)
    sources = db.Column(db.JSON, nullable=False, default=list)
    fetched_at = db.Column(db.DateTime, nullable=False, default=utcnow)
