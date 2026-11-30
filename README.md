# HealthBridge – Integrated Healthcare and Emergency Response System

HealthBridge is a full-stack Flask web application for patients, doctors, hospitals and administrators:
AI-assisted symptom analysis with live medical references, intelligent medical-document OCR that
validates, classifies and structures six report types, doctor discovery with race-safe appointment
booking, medication reminders, a health tracker with charts, a unified medical-history timeline,
and an Emergency SOS (one-tap and hands-free voice) that hospitals can accept and update.

Data lives in **Supabase** – PostgreSQL for all records and a **private Storage bucket** for
uploaded documents.

> **Honesty notes – read before demoing or deploying**
>
> - Symptom analysis gives **preliminary information, not a diagnosis**. The local safety engine is
>   rule-based and **not clinically validated**; it never recommends medicines or doses.
> - OCR can misread text. Every value keeps its confidence; anything uncertain is flagged for review,
>   and a LOW / IN RANGE / HIGH status is only shown when the reference range was printed on that row.
> - HealthBridge reads **written** radiology/imaging reports. It does **not** analyse scan images.
> - The SOS notifies hospitals registered in HealthBridge and its administrators. It **does not
>   dispatch ambulances**; the UI always points to **112**.
> - No regulatory compliance (HIPAA, India DPDP Act, etc.) is claimed. Obtain a security and legal
>   review before handling real patients' data.
> - Accounts created by `seed-sample-data` are fictional and labelled **Sample data**.

---

## 1. Features

| Module                      | What it does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Symptom assessment**      | Guided AI chat _or_ a quick form. Free text with informal language, typos, negation ("no fever") and multiple symptoms. A local safety engine (24 emergency rules, 64 symptoms, 33 conditions) runs **first** and can never be overridden by AI. Gemini (optional) maps the description to the 377-symptom dataset vocabulary; matches against ~190,000 symptom–disease records in PostgreSQL. Output: identified symptoms, possible conditions **with why each is listed**, urgency, warning signs, follow-up questions, next steps and **sources with links**. |
| **Live medical references** | Symptoms the database does not know are looked up live in **MedlinePlus** (U.S. National Library of Medicine, free public API) and, when Gemini is configured, summarised with **Google Search grounding** and citations. Results are cached in PostgreSQL for 30 days. Only short medical terms are ever sent out – never the patient's description.                                                                                                                                                                                                            |
| **Medical reports (OCR)**   | PDF (digital or scanned), JPG, PNG. Validates that the file is a real medical document (resumes, ID cards, visiting cards, photos and screenshots are **rejected and never stored**), classifies it into **Blood Test · Urine Test · Imaging · Radiology · Prescription · Discharge Summary**, extracts patient name and report date from the document, and structures it per category (see §7). Optional **opt-in AI reading** (Gemini vision) for handwriting and poor scans.                                                                                  |
| **Doctors & appointments**  | Search/filter doctors, live slot availability, race-safe booking (unique slot key), cancel/reschedule; doctor dashboard to accept/reject/complete and manage availability.                                                                                                                                                                                                                                                                                                                                                                                       |
| **Medications**             | Reminders with in-app and browser notifications, taken/missed log; optional e-mail reminders.                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| **Health tracker**          | Blood pressure, glucose, weight and heart rate with Chart.js trends and date filters.                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| **Medical history**         | One searchable, filterable timeline of everything above.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| **Emergency SOS**           | One tap or hands-free voice ("Help me" → spoken yes/no confirmation). Sends location and consented medical details to registered hospitals; a hospital accepts atomically and posts status updates the patient sees.                                                                                                                                                                                                                                                                                                                                             |
| **Admin**                   | Users, doctors, hospitals, specializations, appointments, emergencies, audit log.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| **Settings**                | Password, notification and privacy preferences, full data export (JSON), account deletion (also deletes stored documents).                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| **Public site & legal**     | Landing page, Terms of Service, Privacy Policy (lists every outside service and what it receives), Cookie Policy with consent notice, medical disclaimer, accessibility statement, security page with `/.well-known/security.txt`, technical documentation, `robots.txt` and `sitemap.xml`. Registration records Terms acceptance (with version) and explicit health-data consent, and is limited to adults.                                                                                                                                                     |

## 2. Technology

- **Backend:** Python 3.10+ (3.13 recommended), Flask 3, SQLAlchemy 2, Flask-Migrate (Alembic), Flask-Login, Flask-WTF (CSRF), Flask-Limiter, gunicorn.
- **Database:** Supabase PostgreSQL (any PostgreSQL 14+ works) via psycopg 3.
- **Storage:** Supabase Storage, private bucket (local disk fallback for development).
- **OCR:** PyMuPDF (PDF text), Tesseract 5 + OpenCV + Pillow where installed, Gemini vision otherwise. **NLP:** character n-gram TF-IDF (pure-Python port of scikit-learn's, identical scores).
- **AI (optional):** Google Gemini (`google-genai`). **Medical references:** MedlinePlus web service.
- **Frontend:** HTML5, CSS3, vanilla JavaScript, Bootstrap 5, Bootstrap Icons, Chart.js – all self-hosted. One combined, Brotli-compressed, content-hashed stylesheet; typeface Atkinson Hyperlegible Next (Braille Institute) with a metric-matched fallback.

```
healthbridge/
├── app/
│   ├── models/            users, clinical (reports, assessments…), doctors, dataset, hospital, system
│   ├── routes/            16 blueprints (patient, doctor, hospital, admin, API)
│   ├── services/
│   │   ├── ocr_service.py               extraction + analysis pipeline
│   │   ├── classification_service.py    medical-document validation + 6-way classification
│   │   ├── parsers/                     lab.py (blood + urine) · prescription.py · imaging.py · discharge.py · common.py
│   │   ├── ai_document_service.py       opt-in Gemini vision reading
│   │   ├── storage_service.py           Supabase Storage / local disk
│   │   ├── symptom_service.py           local safety engine
│   │   ├── ai_symptom_service.py        Gemini symptom understanding
│   │   ├── symptom_chat_service.py      guided chat (+ local fallback)
│   │   ├── dataset_service.py           CSV → PostgreSQL import, dataset matching
│   │   └── medical_reference_service.py MedlinePlus + grounded AI, cached
│   ├── templates/  static/  data/  utils/  cli.py
├── migrations/            Alembic (PostgreSQL baseline + report-intelligence/RLS migration)
├── database/schema.sql    plain-SQL equivalent of the migrations
├── tests/                 199 automated tests
├── api/index.py  vercel.json      Vercel entry point and config
├── Dockerfile  railway.json  gunicorn.conf.py  Procfile
└── config.py  run.py  requirements.txt  requirements-ocr.txt  requirements-dev.txt  .env.example
```

## 3. Local setup (uv)

Requirements: Python 3.13 (3.10+ works), [uv](https://docs.astral.sh/uv/), Tesseract 5, a Supabase project (free tier is fine).

```bash
cd healthbridge
uv venv --python 3.13 .venv
source .venv/bin/activate                       # Windows: .venv\Scripts\activate
uv pip install -r requirements-dev.txt          # app + local OCR engine + pytest

# Tesseract OCR engine
brew install tesseract                          # macOS
# sudo apt install tesseract-ocr                # Ubuntu/Debian
# Windows: https://github.com/UB-Mannheim/tesseract/wiki, then set TESSERACT_CMD in .env

cp .env.example .env                            # then fill it in (section 4)
flask --app run db upgrade                      # create/upgrade all tables (+ RLS lockdown on Supabase)
flask --app run seed-specializations
flask --app run import-symptom-dataset          # one-time: CSV -> PostgreSQL (idempotent)
flask --app run init-storage                    # create the private Storage bucket
flask --app run create-admin                    # prompts for name, e-mail, password
flask --app run locate-hospitals                # map positions for hospitals (OpenStreetMap), for nearest-hospital SOS
flask --app run check-deploy                    # readiness report (DB, RLS, storage, OCR, AI, MedlinePlus)
python run.py                                   # http://127.0.0.1:5050  (not 5000 – that is AirPlay on macOS)
```

Optional demo data (refuses to run when `APP_ENV=production`): `flask --app run seed-sample-data` creates
8 fictional doctors and one sample patient (password `Sample@1234`), all labelled "Sample data".

Hospital accounts are created by an administrator (**Admin → Hospitals → Add hospital**), never by public sign-up.

## 4. Environment variables (`.env`)

Every variable is documented in `.env.example`. The important ones:

| Variable                                               | Needed for                                                                     | Where to get it                                                                                                       |
| ------------------------------------------------------ | ------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------- |
| `SECRET_KEY`                                           | sessions, CSRF, reset links                                                    | `python -c "import secrets; print(secrets.token_hex(32))"` (≥ 32 chars in production)                                 |
| `DATABASE_URL`                                         | everything                                                                     | Supabase → **Connect** → _Session pooler_ string (port 5432), scheme `postgresql+psycopg://`                          |
| `SUPABASE_URL`                                         | document storage                                                               | `https://<project-ref>.supabase.co`                                                                                   |
| `SUPABASE_SECRET_KEY`                                  | document storage                                                               | Supabase → Project Settings → **API Keys** → _secret_ key (`sb_secret_…`) or legacy `service_role`. Server-side only. |
| `GEMINI_API_KEY`                                       | AI chat, AI symptom understanding, grounded summaries, opt-in document reading | https://aistudio.google.com/apikey – optional; the free tier has small daily quotas                                   |
| `MAIL_*`                                               | password reset, e-mail reminders                                               | any SMTP provider – optional                                                                                          |
| `TRUST_PROXY`                                          | correct client IPs/HTTPS behind a proxy                                        | `true` on Railway (preset in the Dockerfile) and Vercel (automatic)                                                   |
| `CONTACT_EMAIL`                                        | contact shown in the legal pages, footer, security.txt                         | a mailbox you control                                                                                                 |
| `OCR_ENGINE`, `AI_AUTO_READ`, `AI_ESCALATE_CONFIDENCE` | when Gemini reads documents                                                    | defaults: `auto`, `true`, `80` (see §7)                                                                               |

No key is ever hard-coded. Without `GEMINI_API_KEY` the app runs fully on its local engines; without
`SUPABASE_SECRET_KEY` documents are stored on local disk (fine for development, **not** for Railway).

## 5. Deployment

Requirements files: `requirements.txt` is the slim runtime (136 MB installed – fits Vercel's 250 MB
function limit); `requirements-ocr.txt` adds the local OCR engine (Docker/Railway, local); `requirements-dev.txt`
adds pytest. Before the first deploy, run once from your machine against the production database:
`flask --app run db upgrade`, `init-storage`, `seed-specializations`, `import-symptom-dataset`, `create-admin`,
then `check-deploy`.

### Vercel

1. Import the repository in Vercel. `vercel.json` routes every request to `api/index.py` (the Flask app) and runs it in
   Mumbai (`bom1`), next to the Supabase database.
2. Environment variables: `APP_ENV=production`, `SECRET_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SECRET_KEY`,
   `GEMINI_API_KEY`, `CONTACT_EMAIL` (and optionally `MAIL_*`). For serverless, Supabase's **transaction pooler**
   (port 6543) is recommended; prepared statements are already disabled so it works.
3. On Vercel (detected via `VERCEL`): scanned PDFs and photos are read by **Gemini vision** because Tesseract cannot
   be installed; digital PDFs are still read locally. Uploads are capped at 4 MB (Vercel's request limit), proxy
   headers are trusted, and the database pool is kept small. Run migrations from your machine before each deploy
   that changes the schema – Vercel has no release hook.
4. Rate limits are per instance with `memory://`; for strict limits across instances set
   `RATELIMIT_STORAGE_URI` to a Redis URL (e.g. Upstash).

### Railway (Docker)

1. Create a Railway project from the repository. It builds the `Dockerfile` (Python 3.13 + Tesseract) via `railway.json`.
   In the service settings choose the region closest to Mumbai (Southeast Asia / Singapore).
2. Same variables as above (`APP_ENV`, `TRUST_PROXY` and `PORT` are set by the image).
3. Railway runs `flask --app run db upgrade` before each release and checks `/healthz`.
4. Scans are read locally by Tesseract; when it is unsure, Gemini also reads them (see §7).

Production behaviour on both: HTTPS redirect + HSTS, `Secure`/`HttpOnly`/`SameSite` cookies, a CSP that allows
only this origin (no inline scripts, no `eval`), immutable caching of hashed assets, Brotli/gzip compression.

## 6. Symptom analysis – how it works

1. **Safety engine first** (`symptom_service.py`, knowledge base v1.0): phrase matching plus misspelling-tolerant
   TF-IDF matching, negation handling, 24 emergency red-flag rules evaluated **before anything else**, and a
   Low / Moderate / High / Urgent level from red flags, severity, course, duration, background (diabetes,
   heart disease, pregnancy, age ≥ 65 …) and symptom count. Nothing later can lower this level.
2. **AI understanding** (optional): Gemini maps the description to the exact symptom names of the dataset
   (invented names are discarded, negations kept) and lists phrases it could not map.
3. **Dataset matching** in PostgreSQL across ~190,000 observations; ranked by symptom overlap and by how typical
   the combination is for each disease (smoothed share of its records). Shown as overlap, never as a probability.
4. **Live references** for unmapped phrases (MedlinePlus + grounded AI summary with citations) and MedlinePlus
   links for recognised symptoms; cached 30 days.
5. **Result page:** symptoms identified · possible conditions and _why_ · urgency and its reasons · warning signs ·
   trusted-source information · follow-up questions · recommended next steps.

The guided chat collects onset, severity, course and history in at most three questions; the final assessment
always runs on **the patient's own words**, not the AI's paraphrase. Without AI the chat uses a local fallback,
and the quick form is always available.

## 7. Medical document intelligence – how it works

1. **Upload checks:** extension, size, real file signature, file must open (PDF not encrypted, image not a
   decompression bomb). Processing happens **in memory**.
2. **Text extraction:** PDF text layer where present; otherwise 300-dpi rendering → OpenCV clean-up →
   Tesseract with per-word confidence.
   **When Gemini reads too:** the user ticked _Use AI to read this document_; the server has no Tesseract (Vercel);
   or Tesseract's average confidence is below `AI_ESCALATE_CONFIDENCE` (80) or it found no text (`AI_AUTO_READ`).
   Gemini's transcription goes through the same validation and parsers; OCR values are never overwritten, AI only
   fills gaps, and where OCR and AI disagree (e.g. the patient name) both are shown for the user to confirm.
3. **Validation:** multiple independent signals (report structure, patient/doctor/hospital blocks, units,
   reference ranges, clinical sections) are required; resume/ID/visiting-card markers block weak documents.
   Invalid files get _"This file does not appear to be a valid medical document…"_ and are **never stored**.
4. **Classification:** weighted keyword evidence; imaging vs radiology is decided by the stated modality
   (X-ray → Radiology; USG/CT/MRI/Doppler/echo → Imaging); combined lab reports keep blood and urine
   sections separate. Unclear medical documents go to **Needs sorting** for the user to choose.
5. **Category parsers:**
   - **Blood / Urine:** parameter, result, unit and reference range exactly as printed; status **LOW / IN RANGE /
     HIGH** (urine qualitative findings: **ABNORMAL** vs the printed reference), or **NEEDS REVIEW** with the specific
     reason (no range printed, low OCR confidence, unit not read). Microscopy ranges (e.g. `8-10 /hpf`) supported.
   - **Prescription:** medicine form, name, strength, dosage, frequency, duration, route and instructions – only
     what is written; unreadable fragments are shown as "could not read" and flagged.
   - **Imaging / Radiology:** imaging type, examination, body part, clinical history, findings, impression,
     recommendations (multi-line sections).
   - **Discharge summary:** hospital, dates, diagnosis, symptoms/history, examination, investigations, procedures,
     treatment, condition at discharge, discharge medicines, recommendations and follow-up.
6. **Patient name & date** are read only from labelled lines of the document; a name read with low OCR confidence,
   read only by AI, or read differently by OCR and AI is marked **Verify** and can be confirmed by the user.
7. **AI reading** is disclosed on the upload form and in the Privacy Policy. Statuses are always recomputed
   locally from the printed ranges, and every AI-read value, medicine and name is marked for verification.
8. Users can correct text, edit values, change category (details are re-read) and verify reports.

## 8. Security and privacy

- scrypt password hashes, generic login errors with timing equalisation, single-use time-limited reset links.
- Flask-Login sessions (`HttpOnly`, `SameSite=Lax`, `Secure` in production), CSRF on every form and AJAX call.
- Server-side role checks on every route and ownership checks on every record (others' records return 404).
- **Supabase hardening:** Row Level Security enabled on every table and all privileges revoked from the public
  Data API roles (`anon`, `authenticated`) by migration – the public REST API cannot read any table.
- Documents in a **private** bucket under random names, accessed only server-side and streamed through
  owner-checked routes with `no-store` and a restrictive CSP. Rejected files are never stored.
- Content-Security-Policy that allows only this origin (no inline scripts, no `eval`, no third-party hosts),
  all assets self-hosted, HSTS, nosniff, `frame-ancestors 'none'`, permissions policy (microphone and location only
  for this site).
- Rate limits on login, registration, uploads, assessments, chat and SOS; audit log without medical content;
  client IPs are only taken from proxy headers when `TRUST_PROXY` is enabled.
- External services receive the minimum: MedlinePlus gets short medical terms only; Gemini gets symptom text
  and – when disclosed on the upload form – documents. Secrets only come from environment variables.

## 9. Tests

```bash
pytest -q                     # uses TEST_DATABASE_URL (a separate, wiped database) or in-memory SQLite
# The suite first checks your environment; if it says packages are missing, run:
#   uv pip install -r requirements-dev.txt
```

199 tests, no network (Gemini, MedlinePlus and Supabase Storage are mocked; real Tesseract OCR runs on
fixtures generated at runtime). They cover every document type in the specification – blood, urine, X-ray,
ultrasound, MRI, CT, prescription, discharge summary, handwritten prescription, blurry report, resume,
identity card, random photo – plus category isolation, cross-user access, storage backends, privacy of
outbound calls, CSP, and all pre-existing modules. Results: `TEST_RESULTS.md`.

### Interface quality (measured with Lighthouse 12, mobile profile, and Playwright in Chrome)

- Accessibility, Best Practices and SEO: **100** on every page tested (landing, login, register, legal, dashboard,
  emergency, reports, symptoms, health, medicines). Performance 90–92 under Lighthouse's throttled-mobile simulation,
  layout shift 0.
- Keyboard: skip link, visible focus everywhere, focus moved to error summaries and dialogs, Escape cancels the SOS countdown.
- 27 interactive end-to-end checks in Chrome against Supabase (registration with consent, SOS button and simulated voice
  SOS, report upload to private storage, Gemini chat, account deletion) – see `TEST_RESULTS.md`.

## 10. Troubleshooting

| Problem                                                               | Fix                                                                                                                                                                                                                                                                                                           |
| --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DATABASE_URL is not set`                                             | Create `.env` from `.env.example`.                                                                                                                                                                                                                                                                            |
| `Can't connect to the database`                                       | Use the Supabase **Session pooler** string (port 5432) and check the password.                                                                                                                                                                                                                                |
| `check-deploy` shows storage WARN                                     | Add `SUPABASE_URL` and `SUPABASE_SECRET_KEY`, then `flask --app run init-storage`.                                                                                                                                                                                                                            |
| "Tesseract OCR is not installed"                                      | Install Tesseract (§3) or set `TESSERACT_CMD`; digital PDFs still work without it.                                                                                                                                                                                                                            |
| AI features say "unavailable"                                         | No `GEMINI_API_KEY`, or the key's quota is exhausted (HTTP 429). Local engines keep working.                                                                                                                                                                                                                  |
| "No readable text was found"                                          | Upload a sharper, straight, well-lit scan (≥ 200 dpi), or tick _Use AI to read this document_.                                                                                                                                                                                                                |
| "This server has no local OCR engine for scanned pages"               | Expected on Vercel without `GEMINI_API_KEY`: set the key, or upload a digital PDF.                                                                                                                                                                                                                            |
| Voice SOS chip says "Mic blocked"                                     | Allow the microphone for the site in the browser's address bar, then turn voice SOS on again.                                                                                                                                                                                                                 |
| "Your form session expired"                                           | Reload the page (CSRF token expired).                                                                                                                                                                                                                                                                         |
| 429 Too many requests                                                 | Rate limit reached – wait a minute.                                                                                                                                                                                                                                                                           |
| Log full of `code 400, message Bad request version ('\x16\x03\x01…')` | Something is speaking HTTPS to the plain-HTTP dev server. On macOS this is AirPlay Receiver, which owns port 5000 – use the default port 5050 (`python run.py`), or turn off System Settings → General → AirDrop & Handoff → AirPlay Receiver. Also make sure the address bar says `http://`, not `https://`. |
| `flask: command not found`                                            | Activate `.venv` or use `python -m flask --app run …`.                                                                                                                                                                                                                                                        |
