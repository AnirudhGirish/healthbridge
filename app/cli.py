"""Command-line helpers:  flask --app run <command>"""
from datetime import time, timedelta
from getpass import getpass

import click

from .extensions import db
from .models import (Doctor, DoctorAvailability, HealthMeasurement, Medication, MedicationActivity, Specialization, User)
from .services.mail_service import mail_configured, send_mail
from .utils.timeutil import local_now, local_today
from .utils.validators import password_problems, valid_email

SAMPLE_PASSWORD = "Sample@1234"
SPECIALIZATIONS = [
    ("General Medicine", "Primary care for adults: fevers, infections, long-term conditions."),
    ("Cardiology", "Heart and blood-vessel conditions."),
    ("Dermatology", "Skin, hair and nail conditions."),
    ("Pediatrics", "Health care for infants, children and adolescents."),
    ("Orthopedics", "Bones, joints, muscles and injuries."),
    ("Gynecology", "Women's reproductive health."),
    ("ENT", "Ear, nose and throat."),
    ("Neurology", "Brain, spine and nerve conditions."),
    ("Psychiatry", "Mental health."),
    ("Endocrinology", "Diabetes, thyroid and hormone conditions."),
]
# Entirely fictional people for development/demo. Every one is stored with is_sample = True
# and is labelled "Sample data" everywhere it is shown.
SAMPLE_DOCTORS = [
    ("Dr. Sample Asha Rao", "General Medicine", "MBBS, MD (sample)", 12, 500, "Sample Clinic, Bengaluru", [0, 1, 2, 3, 4], (9, 13)),
    ("Dr. Sample Vikram Shah", "Cardiology", "MBBS, DM (sample)", 18, 1200, "Sample Heart Centre, Mumbai", [0, 2, 4], (10, 14)),
    ("Dr. Sample Meera Nair", "Dermatology", "MBBS, MD (sample)", 9, 700, "Sample Skin Clinic, Kochi", [1, 3, 5], (11, 16)),
    ("Dr. Sample Arjun Patil", "Pediatrics", "MBBS, DCH (sample)", 7, 600, "Sample Children's Clinic, Pune", [0, 1, 2, 3, 4, 5], (16, 20)),
    ("Dr. Sample Kavya Reddy", "Orthopedics", "MBBS, MS (sample)", 15, 900, "Sample Ortho Care, Hyderabad", [1, 2, 4], (9, 12)),
    ("Dr. Sample Imran Khan", "ENT", "MBBS, MS (sample)", 11, 650, "Sample ENT Clinic, Delhi", [0, 3, 5], (14, 18)),
    ("Dr. Sample Priya Iyer", "Endocrinology", "MBBS, DM (sample)", 14, 1000, "Sample Diabetes Centre, Chennai", [2, 4, 6], (10, 13)),
    ("Dr. Sample Rohan Desai", "Psychiatry", "MBBS, MD (sample)", 10, 1100, "Sample Mind Clinic, Ahmedabad", [1, 3], (15, 19)),
]


def seed_specializations():
    added = 0
    for name, desc in SPECIALIZATIONS:
        if not Specialization.query.filter_by(name=name).first():
            db.session.add(Specialization(name=name, description=desc))
            added += 1
    db.session.commit()
    return added


def seed_sample_data(with_patient=True):
    seed_specializations()
    created = []
    for i, (name, spec, quals, exp, fee, loc, days, (start, end)) in enumerate(SAMPLE_DOCTORS, 1):
        email = f"doctor{i}@sample.healthbridge.test"
        if User.query.filter_by(email=email).first():
            continue
        user = User(full_name=name, email=email, phone=f"+91 90000 000{i:02d}", role="doctor")
        user.set_password(SAMPLE_PASSWORD)
        user.ensure_related()
        doc = Doctor(user=user, specialization=Specialization.query.filter_by(name=spec).first(), qualifications=quals,
                     experience_years=exp, consultation_fee=fee, location=loc, is_sample=True,
                     bio="SAMPLE RECORD – this is a fictional doctor profile created for development and demonstration. "
                         "It does not describe a real person or real credentials.")
        for d in days:
            doc.availability.append(DoctorAvailability(weekday=d, start_time=time(start), end_time=time(end), slot_minutes=30))
        db.session.add(user)
        created.append(email)
    if with_patient and not User.query.filter_by(email="patient@sample.healthbridge.test").first():
        from datetime import date
        p = User(full_name="Sample Patient", email="patient@sample.healthbridge.test", phone="+91 90000 00100",
                 date_of_birth=date(1990, 5, 14), role="patient")
        p.set_password(SAMPLE_PASSWORD)
        p.ensure_related()
        p.medical_background.blood_group = "O+"
        p.medical_background.allergies = "Sample: penicillin"
        p.emergency_contact.name, p.emergency_contact.phone, p.emergency_contact.relationship = "Sample Contact", "+91 90000 00101", "Sibling"
        db.session.add(p)
        db.session.flush()
        now = local_now().replace(minute=0, second=0, microsecond=0)
        for k in range(10):  # sample measurements so the charts are not empty in a demo
            db.session.add(HealthMeasurement(user_id=p.id, measured_at=now - timedelta(days=3 * (9 - k), hours=k % 3),
                                             systolic=118 + (k * 7) % 12, diastolic=76 + (k * 5) % 9,
                                             glucose=92 + (k * 11) % 25, weight=70.5 - k * 0.2, heart_rate=68 + (k * 3) % 10,
                                             notes="Sample data"))
        med = Medication(user_id=p.id, name="Sample Vitamin D", dosage="1 tablet (sample)", frequency="Once daily",
                         reminder_time=time(8, 0), start_date=local_today() - timedelta(days=7), notes="Sample data")
        db.session.add(med)
        db.session.flush()
        db.session.add(MedicationActivity(medication_id=med.id, user_id=p.id, activity_date=local_today() - timedelta(days=1), status="taken"))
        created.append(p.email)
    db.session.commit()
    return created


def register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--name", prompt="Full name")
    @click.option("--email", prompt="Email")
    @click.option("--phone", prompt="Phone", default="+91 00000 00000")
    @click.option("--password", default=None, help="Omit to be prompted securely.")
    def create_admin(name, email, phone, password):
        """Create (or promote) an administrator account."""
        email_ok = valid_email(email)
        if not email_ok:
            raise click.ClickException("Invalid email address.")
        if password is None:
            password = getpass("Password: ")
            if password != getpass("Confirm password: "):
                raise click.ClickException("Passwords do not match.")
        problems = password_problems(password)
        if problems:
            raise click.ClickException("Password needs " + ", ".join(problems) + ".")
        user = User.query.filter_by(email=email_ok).first()
        if user is None:
            user = User(full_name=name, email=email_ok, phone=phone)
            db.session.add(user)
        user.role, user.is_active = "admin", True
        user.set_password(password)
        user.ensure_related()
        db.session.commit()
        click.echo(f"Administrator ready: {email_ok}")

    @app.cli.command("seed-specializations")
    def seed_specs_cmd():
        """Insert the standard list of medical specializations."""
        click.echo(f"Added {seed_specializations()} specializations.")

    @app.cli.command("seed-sample-data")
    def seed_sample_cmd():
        """Insert clearly labelled SAMPLE doctors and one sample patient (development only)."""
        if app.config["ENV_NAME"] == "production":
            raise click.ClickException("Refusing to load sample data in production.")
        created = seed_sample_data()
        click.echo(f"Created {len(created)} sample accounts (password for all: {SAMPLE_PASSWORD}):")
        for e in created:
            click.echo(f"  {e}")

    @app.cli.command("import-symptom-dataset")
    @click.option("--path", default=None, help="Path to medical_symptoms_cleaned.csv (default: the bundled dataset).")
    def import_dataset_cmd(path):
        """Import the bundled symptom CSV into the database (idempotent; run once)."""
        from .services import dataset_service
        try:
            stats = dataset_service.import_symptom_dataset(
                path,
                progress=lambda s: click.echo(f"  imported {s['records']} observations, {s['edges']} symptom links..."),
            )
        except FileNotFoundError as exc:
            raise click.ClickException(str(exc))
        click.echo(
            f"Done. symptoms={stats['symptoms']} diseases={stats['diseases_total']} "
            f"observations={stats['records']} symptom_links={stats['edges']} "
            f"duplicates_skipped={stats['skipped_duplicates']}"
        )

    @app.cli.command("send-reminders")
    def send_reminders():
        """E-mail medication reminders due in the last 15 minutes. Run from cron / Task Scheduler.
        Does nothing unless MAIL_* is configured."""
        if not mail_configured():
            click.echo("E-mail is not configured; no reminders sent.")
            return
        now, today = local_now(), local_today()
        window_start = (now - timedelta(minutes=15)).time()
        sent = 0
        for med in Medication.query.all():
            u = med.user.ensure_related()
            if not (u.is_active and u.profile.notify_email and u.profile.notify_medication and med.is_current(today)):
                continue
            if window_start < med.reminder_time <= now.time():
                if send_mail(u.email, f"Medication reminder: {med.name}",
                             f"Hello {u.full_name},\n\nThis is your reminder for {med.name} ({med.dosage}) at "
                             f"{med.reminder_time:%I:%M %p}.\n\nHealthBridge"):
                    sent += 1
        click.echo(f"Sent {sent} reminder e-mails.")

    @app.cli.command("init-storage")
    def init_storage_cmd():
        """Create the PRIVATE Supabase Storage bucket for medical reports (idempotent)."""
        from .services import storage_service
        try:
            click.echo(storage_service.ensure_bucket())
        except storage_service.StorageError as exc:
            raise click.ClickException(str(exc))

    @app.cli.command("migrate-uploads-to-supabase")
    def migrate_uploads_cmd():
        """Copy reports stored on local disk into the private Supabase bucket, then remove the local copy."""
        import os
        from .models import MedicalReport
        from .services import ocr_service, storage_service
        if storage_service.active_backend() != "supabase":
            raise click.ClickException("Supabase Storage is not configured (SUPABASE_URL / SUPABASE_SECRET_KEY).")
        moved = missing = 0
        for r in MedicalReport.query.filter_by(storage_backend="local"):
            data = storage_service.get(ocr_service.report_key(r), "local")
            if data is None:
                missing += 1
                continue
            storage_service.put(ocr_service.report_key(r), data, r.mime_type)
            r.storage_backend = "supabase"
            db.session.commit()
            try:
                os.remove(ocr_service.report_path(r))
            except OSError:
                pass
            moved += 1
        click.echo(f"Moved {moved} report file(s) to Supabase Storage; {missing} had no local file.")

    @app.cli.command("check-deploy")
    def check_deploy_cmd():
        """Readiness check: database, Supabase RLS lockdown, storage, OCR engine, AI and MedlinePlus."""
        from sqlalchemy import text
        from .services import gemini_config, storage_service
        ok = True

        def line(good, label, detail=""):
            nonlocal ok
            ok = ok and good is not False
            mark = "OK  " if good else ("WARN" if good is None else "FAIL")
            click.echo(f"[{mark}] {label}{' - ' + detail if detail else ''}")

        try:
            db.session.execute(text("SELECT 1"))
            line(True, "Database connection", db.engine.url.render_as_string(hide_password=True).split("@")[-1])
        except Exception as exc:  # noqa: BLE001
            line(False, "Database connection", str(exc)[:120])
            raise SystemExit(1)
        if db.engine.dialect.name == "postgresql":
            version = db.session.execute(text("SELECT version_num FROM alembic_version")).scalar()
            line(True, "Schema version", version)
            off = db.session.execute(text("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity")).scalar()
            line(off == 0, "Row Level Security on every public table", f"{off} table(s) without RLS" if off else "")
            has_anon = db.session.execute(text("SELECT 1 FROM pg_roles WHERE rolname='anon'")).scalar()
            if has_anon:
                exposed = db.session.execute(text("SELECT has_table_privilege('anon', 'public.users', 'SELECT')")).scalar()
                line(not exposed, "Public Data API cannot read users", "anon CAN read users - run: flask --app run db upgrade" if exposed else "")
            symptoms = db.session.execute(text("SELECT count(*) FROM symptoms")).scalar()
            line(symptoms > 0 or None, "Symptom dataset imported", f"{symptoms} symptoms")
        try:
            backend = storage_service.active_backend()
            if backend == "supabase":
                line(True, "Document storage", "Supabase: " + storage_service.ensure_bucket())
            else:
                line(None if app.config["ENV_NAME"] != "production" else False, "Document storage",
                     "local disk (set SUPABASE_URL + SUPABASE_SECRET_KEY for hosted deployments)")
        except Exception as exc:  # noqa: BLE001
            line(False, "Document storage", str(exc)[:160])
        try:
            import pytesseract
            if app.config.get("TESSERACT_CMD"):
                pytesseract.pytesseract.tesseract_cmd = app.config["TESSERACT_CMD"]
            line(True, "Tesseract OCR", str(pytesseract.get_tesseract_version()))
        except Exception:  # noqa: BLE001
            line(False, "Tesseract OCR", "not installed - scanned documents cannot be read")
        if not gemini_config.is_configured():
            line(None, "Gemini AI", "not configured (local engines only)")
        else:
            try:  # one tiny real request: proves the key, model, quota and billing all work
                from google.genai import types
                client = gemini_config.get_client()  # keep a reference: the SDK closes unreferenced clients
                client.models.generate_content(
                    model=gemini_config.gemini_model_name(), contents="Reply with the word OK.",
                    config=types.GenerateContentConfig(max_output_tokens=5,
                                                       http_options=types.HttpOptions(timeout=20_000)))
                line(True, "Gemini AI", gemini_config.gemini_model_name() + " answered a test request")
            except Exception as exc:  # noqa: BLE001
                msg = str(exc)
                hint = ("billing: prepaid credits depleted - top up in AI Studio" if "402" in msg or "prepayment" in msg
                        else "quota exhausted (429) - wait or upgrade the plan" if "429" in msg
                        else "key rejected" if "401" in msg or "403" in msg or "API key" in msg
                        else msg[:120])
                line(None, "Gemini AI", f"configured but not usable ({hint}); AI features fall back to local engines")
        try:
            from .services.medical_reference_service import search_medlineplus
            line(bool(search_medlineplus("headache", 1)), "MedlinePlus web service reachable")
        except Exception as exc:  # noqa: BLE001
            line(None, "MedlinePlus web service reachable", str(exc)[:120])
        line(app.config["MAIL_SERVER"] != "" or None, "E-mail (password reset, reminders)",
             "configured" if app.config["MAIL_SERVER"] else "not configured")
        click.echo("Ready." if ok else "Not ready - fix the FAIL items above.")
        if not ok:
            raise SystemExit(1)

    @app.cli.command("locate-hospitals")
    @click.option("--all", "redo", is_flag=True, help="Look up every hospital again, not only those without a location.")
    def locate_hospitals_cmd(redo):
        """Look up map positions for hospitals from their addresses (OpenStreetMap)."""
        from .models import HospitalProfile
        from .services import hospital_locator as loc
        found = missing = 0
        for p in HospitalProfile.query.order_by(HospitalProfile.id):
            if p.has_location and not redo:
                click.echo(f"  kept      {p.hospital_name}: {float(p.latitude):.6f}, {float(p.longitude):.6f}")
                continue
            hit = loc.geocode(p.address, p.hospital_name)
            if hit:
                loc.set_location(p, hit["lat"], hit["lon"], hit["label"], "geocoded")
                found += 1
                click.echo(f"  found     {p.hospital_name}: {hit['lat']}, {hit['lon']}  ({hit['label'][:80]})")
            else:
                missing += 1
                click.echo(f"  NOT FOUND {p.hospital_name} ({p.address}) - enter its coordinates in Admin > Hospitals")
            db.session.commit()
        click.echo(f"Done: {found} located, {missing} need coordinates entered by hand.")

    @app.cli.command("escalate-sos")
    def escalate_sos_cmd():
        """Alert the next nearest hospital for SOS requests nobody accepted in time (optional cron job)."""
        from .services import emergency_service
        click.echo(f"Escalated {emergency_service.refresh_open_requests()} request(s).")

