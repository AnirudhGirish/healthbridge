"""Gunicorn settings (used by the Dockerfile and Procfile)."""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8080')}"
# One process with threads keeps the in-memory rate limiter exact. To scale out to more
# workers/instances set RATELIMIT_STORAGE_URI=redis://... and raise WEB_CONCURRENCY.
workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
threads = int(os.environ.get("GUNICORN_THREADS", "8"))
worker_class = "gthread"
# OCR of a multi-page scanned PDF can take a while; never kill a request mid-scan.
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "180"))
graceful_timeout = 30
keepalive = 5
max_requests = 500          # recycle workers periodically (bounded memory with OpenCV/Tesseract)
max_requests_jitter = 50
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info")
# Do not log query strings (they never contain medical data, but stay conservative)
access_log_format = '%(h)s "%(m)s %(U)s %(H)s" %(s)s %(b)s %(L)ss'
