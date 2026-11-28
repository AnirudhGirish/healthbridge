"""Shared Gemini configuration for the AI services.

All AI features read their credentials and model name from here so the two
services can never drift apart again (they previously defaulted to different
models, one of which has been retired by Google).
"""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

# Validated against the Gemini API: gemini-2.5-flash is retired (404 for new
# users); gemini-3.5-flash-lite is current and available.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT_MS = 60_000  # 60 seconds per request


def gemini_api_key():
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def gemini_model_name():
    return (os.getenv("GEMINI_MODEL") or "").strip() or DEFAULT_MODEL


def is_configured():
    return bool(gemini_api_key())


def get_client():
    """Return a configured genai client, or None when the API key is missing."""
    if not is_configured():
        return None
    from google import genai

    return genai.Client(api_key=gemini_api_key())
