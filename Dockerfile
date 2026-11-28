# HealthBridge production image (Railway / any container host)
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    TRUST_PROXY=1 \
    PORT=8080

# Tesseract OCR engine + English language data (needed for scanned documents and photos)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY requirements.txt requirements-ocr.txt ./
RUN uv pip install --system --no-cache -r requirements-ocr.txt

COPY . .
RUN useradd --create-home --uid 10001 app && mkdir -p private_uploads && chown -R app:app /app
USER app

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/healthz',timeout=4)"
CMD ["gunicorn", "-c", "gunicorn.conf.py", "run:app"]
