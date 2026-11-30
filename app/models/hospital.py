from ..extensions import db
from .base import TimestampMixin


class HospitalProfile(TimestampMixin, db.Model):
    __tablename__ = "hospital_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    hospital_name = db.Column(db.String(160), nullable=False)
    address = db.Column(db.String(400), nullable=False)
    # map position used to route an SOS to the nearest hospital (None = unknown, alerted last)
    latitude = db.Column(db.Numeric(9, 6))
    longitude = db.Column(db.Numeric(9, 6))
    location_source = db.Column(db.String(20))   # geocoded | manual
    location_label = db.Column(db.String(300))   # what the geocoder matched, shown to the admin to confirm

    @property
    def has_location(self):
        return self.latitude is not None and self.longitude is not None
    user = db.relationship("User", backref=db.backref("hospital_profile", uselist=False, cascade="all, delete-orphan"))
