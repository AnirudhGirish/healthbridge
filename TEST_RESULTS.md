# Test results

**Date:** 28 November 2026 · Python 3.13 · pytest 9 · Flask 3.1 · SQLAlchemy 2.1 · psycopg 3.3 · PyMuPDF 1.28 · Tesseract 5.5.5 · macOS

## Automated suite (`pytest -q`)

| Database | Result |
|---|---|
| PostgreSQL 16 (same engine as Supabase) | **199 passed**, 0 failed |
| SQLite in-memory | 198 passed, 1 skipped (the 6-thread booking race needs a real database server) |
| Fresh virtual environment built from `requirements-dev.txt` | 199 passed |

Before any test runs, the suite checks that every package in `requirements-dev.txt` is installed and otherwise stops
with one instruction (`uv pip install -r requirements-dev.txt`). Without this, a stale environment missing a single
package (e.g. `defusedxml`) showed up as 12 unrelated-looking failures in the symptom and reference tests.

**MRI and CT** have dedicated tests: an MRI knee report and an HRCT chest report, each as a digital PDF and as a
scanned image read by Tesseract, checking modality, body part, examination, clinical history, technique, multi-line
findings, impression, recommendation, patient and date; both appear only under Imaging, never Radiology; an MRI that
mentions a comparison X-ray stays Imaging; a discharge summary that mentions a CT scan stays a discharge summary.
These tests found and fixed a real bug: an HRCT chest report had been filed under "Needs sorting".

No network: Gemini, MedlinePlus and Supabase Storage are mocked and real keys are blanked. OCR is real (Tesseract on
PDFs and images generated at runtime). Coverage includes every document type in the specification, category isolation,
cross-user access, OCR → AI routing (low confidence, no local OCR, AI transcript always marked “verify”), storage backends,
privacy of outbound calls, registration consent and 18+ rule, legal pages, cookie notice, CSS bundle and caching, CSP,
Vercel limits, the pure-Python TF-IDF port, and all pre-existing modules.

## Live checks against the hosted Supabase project (database, Storage, Gemini, MedlinePlus)

* `flask --app run check-deploy`: database, schema head `c7d2a91e4f30`, Row Level Security on every table, Data API
  locked down, dataset (377 symptoms / 189,647 records), private bucket, Tesseract, Gemini answering, MedlinePlus – all OK.
  E-mail not configured (password reset and e-mail reminders show “coming soon”).
* **27 interactive end-to-end checks in Chrome** (Playwright), all passing, run twice on the final code:
  keyboard skip link and focus; cookie notice shown and remembered; live password rules; under-18 and missing consent
  rejected with focused error summary; registration with consent; show-password toggle; dashboard next step;
  SOS button countdown, focus on Cancel, Escape cancels; SOS sent with GPS and shown on the request page;
  **voice SOS with a simulated speech engine** – listening state in top bar and page, “help me” starts the countdown
  with no button, “cancel” stops it, no re-trigger during the quiet period, keeps listening on other pages, wake phrase
  works anywhere, chip turns it off; report upload through the file picker to private Storage, read and filed as Blood
  Test with LOW/HIGH; original opens from private storage; Gemini chat replies; account deletion (records and files).
  Test accounts were removed afterwards.
* **Render sweep:** 46 page renders (11 public + 12 signed-in, desktop and mobile) – no JS errors, console errors or
  failed requests. Doctor and admin dashboards, report detail and symptom result pages reviewed visually.
* **Vercel runtime simulation:** clean environment with only `requirements.txt` (136 MB installed, no Tesseract),
  `VERCEL=1`: a scanned blood report was read by Gemini, filed as Blood Test, LOW / IN RANGE / HIGH computed locally,
  the row without a range marked NEEDS REVIEW, everything marked “read by AI – verify”, file stored in Supabase Storage,
  then deleted cleanly.
* **Dataset import** (CSV → PostgreSQL, pandas-free): 377 symptoms, 773 diseases, 189,647 records in 20 s; re-import adds 0.

## Lighthouse 12 (mobile profile, throttled)

| Page | Performance | Accessibility | Best practices | SEO | CLS |
|---|---|---|---|---|---|
| Landing | 96 | 100 | 100 | 100 | 0 |
| Dashboard | 95 | 100 | 100 | 100 | 0 |
| Emergency | 95 | 100 | 100 | 100 | 0 |
| Login, register, privacy, docs, reports, symptoms, health, medicines | 90–92 | 100 | 100 | 100 | 0 |

(Measured on the development server; the last three rows were measured before the final font and caching fixes.)

## Not automated
* Real speech recognition (the browser's speech service) – manual checklist in `VOICE_SOS_SETUP.md`; the logic is
  covered by the simulated-speech checks above.
* Building the Docker image and a live Vercel deployment – Docker and a linked Vercel project are not available on the
  development machine. Both configurations are in the repository and the Vercel runtime was simulated as above.
