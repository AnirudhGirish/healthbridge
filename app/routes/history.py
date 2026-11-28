from datetime import datetime, time

from flask import Blueprint, render_template, request, url_for
from flask_login import current_user

from ..models import (Appointment, EmergencyRequest, HealthMeasurement, MedicalReport, MedicationActivity,
                      SymptomAssessment)
from ..utils.decorators import patient_required
from ..utils.timeutil import to_local
from ..utils.validators import clean, parse_date

bp = Blueprint("history", __name__, url_prefix="/history")

TYPES = {
    "assessment": ("Symptom assessments", "bi-clipboard2-pulse", "primary"),
    "report": ("Reports & OCR results", "bi-file-earmark-medical", "info"),
    "appointment": ("Appointments", "bi-calendar-check", "success"),
    "medication": ("Medication activity", "bi-capsule", "warning"),
    "measurement": ("Health measurements", "bi-heart-pulse", "danger"),
    "emergency": ("Emergency requests", "bi-exclamation-octagon", "danger"),
}


def build_timeline(user_id, types=None, limit_each=None):
    """Merge every record type that belongs to `user_id` into one list of dicts (newest first)."""
    types = types or TYPES.keys()
    items = []

    def lim(q):
        return q.limit(limit_each).all() if limit_each else q.all()

    if "assessment" in types:
        for a in lim(SymptomAssessment.query.filter_by(user_id=user_id).order_by(SymptomAssessment.created_at.desc())):
            items.append(dict(type="assessment", when=to_local(a.created_at), title=f"Symptom assessment – {a.risk_level} risk",
                              text=a.description[:160], url=url_for("symptoms.detail", assessment_id=a.id)))
    if "report" in types:
        for r in lim(MedicalReport.query.filter_by(user_id=user_id).order_by(MedicalReport.created_at.desc())):
            n = len(r.results)
            items.append(dict(type="report", when=to_local(r.created_at), title=f"Report uploaded – {r.original_filename}",
                              text=f"{r.category} · OCR {r.ocr_status}" + (f" · {n} value{'s' if n != 1 else ''} extracted" if n else "")
                              + (" · verified" if r.is_verified else ""),
                              url=url_for("reports.detail", report_id=r.id)))
    if "appointment" in types:
        for a in lim(Appointment.query.filter_by(patient_id=user_id).order_by(Appointment.appt_date.desc())):
            items.append(dict(type="appointment", when=datetime.combine(a.appt_date, a.start_time),
                              title=f"Appointment with {a.doctor.name}",
                              text=f"{a.doctor.specialization.name if a.doctor.specialization else 'General'} · {a.status.title()}",
                              url=url_for("appointments.detail", appointment_id=a.id)))
    if "medication" in types:
        for m in lim(MedicationActivity.query.filter_by(user_id=user_id).order_by(MedicationActivity.recorded_at.desc())):
            items.append(dict(type="medication", when=to_local(m.recorded_at),
                              title=f"{m.medication.name} marked {m.status}", text=f"{m.medication.dosage} · {m.medication.frequency}",
                              url=url_for("medications.index") + "#history"))
    if "measurement" in types:
        for h in lim(HealthMeasurement.query.filter_by(user_id=user_id).order_by(HealthMeasurement.measured_at.desc())):
            items.append(dict(type="measurement", when=h.measured_at, title="Health measurement",
                              text=h.summary() + (f" — {h.notes}" if h.notes else ""), url=url_for("health.index") + f"#m-{h.id}"))
    if "emergency" in types:
        for e in lim(EmergencyRequest.query.filter_by(user_id=user_id).order_by(EmergencyRequest.created_at.desc())):
            items.append(dict(type="emergency", when=to_local(e.created_at), title="Emergency SOS request",
                              text=f"Status: {e.status.replace('_', ' ').title()} · Location: {e.location_text}",
                              url=url_for("emergency.detail", request_id=e.id)))
    items.sort(key=lambda i: i["when"], reverse=True)
    return items


@bp.route("/")
@patient_required
def index():
    kind = request.args.get("type", "")
    q = clean(request.args.get("q"), 80).lower()
    start, end = parse_date(request.args.get("from")), parse_date(request.args.get("to"))
    order = "asc" if request.args.get("sort") == "asc" else "desc"
    items = build_timeline(current_user.id, [kind] if kind in TYPES else None)
    if q:
        items = [i for i in items if q in i["title"].lower() or q in (i["text"] or "").lower()]
    if start:
        items = [i for i in items if i["when"] >= datetime.combine(start, time.min)]
    if end:
        items = [i for i in items if i["when"] <= datetime.combine(end, time.max)]
    if order == "asc":
        items.reverse()
    page = max(request.args.get("page", 1, type=int), 1)
    per = 25
    total = len(items)
    return render_template("history.html", items=items[(page - 1) * per: page * per], total=total, page=page,
                           pages=max((total + per - 1) // per, 1), types=TYPES,
                           f={"type": kind, "q": q, "from": request.args.get("from", ""), "to": request.args.get("to", ""),
                              "sort": order})
