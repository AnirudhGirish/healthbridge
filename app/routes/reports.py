from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db, limiter
from ..models import REPORT_CATEGORIES, MedicalReport, OCRExtractionResult
from ..services import ai_document_service
from ..services import ocr_service as ocr
from ..services import storage_service as storage
from ..services.audit_service import audit
from ..utils.decorators import patient_required
from ..utils.timeutil import get_owned
from ..utils.validators import clean

bp = Blueprint("reports", __name__, url_prefix="/reports")
SIX = ocr.SIX_CATEGORIES


def _owned_result(report, result_id):
    row = db.session.get(OCRExtractionResult, result_id)
    if row is None or row.report_id != report.id:
        abort(404)
    return row


@bp.route("/")
@patient_required
def index():
    category = request.args.get("category", "")
    query = MedicalReport.query.filter_by(user_id=current_user.id)
    if category in REPORT_CATEGORIES:
        query = query.filter_by(category=category)
    reports = query.order_by(MedicalReport.created_at.desc()).all()
    counts = dict(db.session.query(MedicalReport.category, db.func.count(MedicalReport.id))
                  .filter(MedicalReport.user_id == current_user.id)
                  .group_by(MedicalReport.category).all())
    return render_template("reports/index.html", reports=reports, categories=SIX, all_categories=REPORT_CATEGORIES,
                           active_category=category if category in REPORT_CATEGORIES else "", counts=counts,
                           total=sum(counts.values()), ai_available=ai_document_service.available(),
                           local_ocr=ocr.local_ocr_enabled())


@bp.route("/upload", methods=["POST"])
@patient_required
@limiter.limit("30 per hour")
def upload():
    wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    def fail(message, code=400):
        if wants_json:
            return jsonify(ok=False, error=message), code
        flash(message, "danger")
        return redirect(url_for("reports.index"))

    file = request.files.get("file")
    if file is None:
        return fail("No file was selected.")
    category = clean(request.form.get("category"), 50)
    use_ai = bool(request.form.get("use_ai")) and ai_document_service.available()
    try:
        data, meta = ocr.validate_upload(file)
    except ocr.UploadError as exc:
        return fail(str(exc))

    # Analyse in memory first: nothing is stored unless it is a valid medical document.
    analysis = ocr.analyse_document(data, meta["mime_type"], category=category if category in SIX else None, use_ai=use_ai)
    if analysis["status"] == "rejected":
        audit("report.rejected", details=f"type={meta['mime_type']}", commit=True)
        return fail(ocr.NOT_MEDICAL_MESSAGE, 422)
    if analysis["status"] == "no_text":
        audit("report.no_text", details=f"type={meta['mime_type']}", commit=True)
        return fail(analysis["error"], 422)
    if analysis["status"] == "unavailable":
        return fail(analysis["error"] + " Nothing was saved – please try again later.", 503)
    if analysis["status"] != "completed":
        return fail(analysis["error"] or "The document could not be processed.", 422)

    stored = ocr.new_stored_name(meta["ext"])
    key = f"{current_user.id}/{stored}"
    try:
        backend = storage.put(key, data, meta["mime_type"])
    except storage.StorageError as exc:
        return fail(str(exc), 503)
    report = MedicalReport(user_id=current_user.id, original_filename=meta["original_filename"], stored_filename=stored,
                           mime_type=meta["mime_type"], file_size=meta["file_size"], storage_backend=backend)
    try:
        ocr.apply_analysis(report, analysis)
        if category in SIX:
            report.category_confidence = None  # chosen by the user, not auto-detected
        db.session.add(report)
        db.session.flush()
        audit("report.upload", "MedicalReport", report.id,
              f"type={meta['mime_type']} size={meta['file_size']} category={report.category} ai={int(report.ai_assisted)}")
        db.session.commit()
    except Exception:
        db.session.rollback()
        storage.delete(key, backend)  # never leave an orphaned file behind
        current_app.logger.exception("Saving report failed")
        return fail("The report could not be saved. Please try again.", 500)

    url = url_for("reports.detail", report_id=report.id)
    if wants_json:
        return jsonify(ok=True, id=report.id, status=report.ocr_status, category=report.category,
                       notice=report.ocr_error, redirect=url)
    flash(f"Report uploaded and filed under {report.category}.", "success")
    return redirect(url)


@bp.route("/<int:report_id>")
@patient_required
def detail(report_id):
    return render_template("reports/detail.html", r=get_owned(MedicalReport, report_id), categories=REPORT_CATEGORIES,
                           ai_available=ai_document_service.available())


@bp.route("/<int:report_id>/file")
@patient_required
def file(report_id):
    """Owner-only delivery from private storage (never a public or signed URL)."""
    report = get_owned(MedicalReport, report_id)
    try:
        data = ocr.load_file(report)
    except storage.StorageError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("reports.detail", report_id=report.id))
    if data is None:
        abort(404)
    audit("report.view_file", "MedicalReport", report.id, commit=True)
    disposition = "attachment" if request.args.get("download") else "inline"
    safe_name = "".join(c for c in report.original_filename if c.isalnum() or c in "._- ")[:120] or "report"
    resp = Response(data, mimetype=report.mime_type)
    resp.headers["Content-Disposition"] = f'{disposition}; filename="{safe_name}"'
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; object-src 'self'"
    return resp


@bp.route("/<int:report_id>/rescan", methods=["POST"])
@patient_required
@limiter.limit("30 per hour")
def rescan(report_id):
    report = get_owned(MedicalReport, report_id)
    try:
        data = ocr.load_file(report)
    except storage.StorageError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("reports.detail", report_id=report.id))
    if data is None:
        flash("The original file is no longer available, so it cannot be rescanned.", "danger")
        return redirect(url_for("reports.detail", report_id=report.id))
    use_ai = bool(request.form.get("use_ai")) and ai_document_service.available()
    analysis = ocr.analyse_document(data, report.mime_type, category=report.category if report.category in SIX else None,
                                    use_ai=use_ai)
    if analysis["status"] != "completed":
        # keep the existing (previously accepted) data untouched
        flash((analysis["error"] or "Rescanning failed.") + " Your existing report data was kept.", "warning")
    else:
        ocr.apply_analysis(report, analysis)
        audit("report.rescan", "MedicalReport", report.id)
        db.session.commit()
        flash("The report was scanned again.", "success")
    return redirect(url_for("reports.detail", report_id=report.id))


@bp.route("/<int:report_id>/text", methods=["POST"])
@patient_required
def save_text(report_id):
    """Save the user's corrections to the extracted text (optionally rebuild details from it)."""
    report = get_owned(MedicalReport, report_id)
    report.corrected_text = (request.form.get("text") or "").replace("\r\n", "\n")[:200000]
    report.is_verified = bool(request.form.get("verified"))
    if request.form.get("reparse"):
        ocr.reparse_from_text(report)
    audit("report.correct_text", "MedicalReport", report.id)
    db.session.commit()
    flash("Your corrections were saved.", "success")
    return redirect(url_for("reports.detail", report_id=report.id))


@bp.route("/<int:report_id>/meta", methods=["POST"])
@patient_required
def update_meta(report_id):
    report = get_owned(MedicalReport, report_id)
    category = clean(request.form.get("category"), 50)
    name = clean(request.form.get("patient_name"), 150)
    changed = False
    if category in REPORT_CATEGORIES and category != report.category:
        report.category, report.category_confidence = category, None
        ocr.reparse_from_text(report, source="ocr")  # re-read the details for the new category
        changed = True
    if request.form.get("confirm_name") and name:
        report.patient_name, report.name_needs_review = name, False
        ocr.recompute_review_notes(report)
        changed = True
    if changed:
        audit("report.update_meta", "MedicalReport", report.id)
        db.session.commit()
        flash("Report details updated.", "success")
    return redirect(url_for("reports.detail", report_id=report.id))


def _apply_row(row, form):
    name, value = clean(form.get("test_name"), 150), clean(form.get("value"), 50)
    if not name or not value:
        return "Test name and value are required."
    row.test_name, row.value = name, value
    row.unit = clean(form.get("unit"), 40) or None
    row.reference_range = clean(form.get("reference_range"), 80) or None
    row.is_verified = bool(form.get("is_verified"))
    row.user_corrected = True
    if row.is_verified:
        row.low_confidence = False
    trusted = row.is_verified or not row.low_confidence
    numeric = ocr.compute_flag(row.value, row.unit, row.reference_range, trusted=trusted)
    if numeric is None and trusted and row.reference_range:
        numeric = ocr.lab._qualitative_flag(row.value, row.reference_range)
    row.flag = numeric
    row.review_reason = ocr.lab.review_reason({"value": row.value, "unit": row.unit, "reference_range": row.reference_range,
                                               "flag": row.flag, "section": row.section}, not trusted)
    return None


@bp.route("/<int:report_id>/results/add", methods=["POST"])
@patient_required
def add_result(report_id):
    report = get_owned(MedicalReport, report_id)
    row = OCRExtractionResult(report_id=report.id, position=len(report.results), test_name="", value="", source="user",
                              section=report.category if report.category in ("Blood Test", "Urine Test") else None)
    error = _apply_row(row, request.form)
    if error:
        flash(error, "danger")
    else:
        db.session.add(row)
        db.session.flush()
        db.session.refresh(report)
        ocr.recompute_review_notes(report)
        db.session.commit()
        flash("Value added.", "success")
    return redirect(url_for("reports.detail", report_id=report.id) + "#values")


@bp.route("/<int:report_id>/results/<int:result_id>", methods=["POST"])
@patient_required
def update_result(report_id, result_id):
    report = get_owned(MedicalReport, report_id)
    row = _owned_result(report, result_id)
    if request.form.get("_action") == "delete":
        db.session.delete(row)
        db.session.flush()
        db.session.refresh(report)
        ocr.recompute_review_notes(report)
        db.session.commit()
        flash("Value removed.", "info")
    else:
        error = _apply_row(row, request.form)
        if error:
            db.session.rollback()
            flash(error, "danger")
        else:
            ocr.recompute_review_notes(report)
            audit("report.correct_value", "OCRExtractionResult", row.id)
            db.session.commit()
            flash("Value saved.", "success")
    return redirect(url_for("reports.detail", report_id=report.id) + "#values")


@bp.route("/<int:report_id>/delete", methods=["POST"])
@patient_required
def delete(report_id):
    report = get_owned(MedicalReport, report_id)
    ocr.delete_file(report)
    db.session.delete(report)
    audit("report.delete", "MedicalReport", report_id)
    db.session.commit()
    flash("Report deleted.", "info")
    return redirect(url_for("reports.index"))
