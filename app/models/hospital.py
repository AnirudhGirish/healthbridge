from ..extensions import db
from .base import TimestampMixin


class HospitalProfile(TimestampMixin, db.Model):
    __tablename__ = "hospital_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    hospital_name = db.Column(db.String(160), nullable=False)
    address = db.Column(db.String(400), nullable=False)
    user = db.relationship("User", backref=db.backref("hospital_profile", uselist=False, cascade="all, delete-orphan"))
