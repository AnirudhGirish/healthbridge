"""Live medical reference retrieval from trusted sources, cached in the database.

Two sources, used together when available:

1. MedlinePlus (U.S. National Library of Medicine) health-topics web service -
   free, public, no key, government-curated patient information. Always tried
   (MEDLINEPLUS_ENABLED). Usage policy: at most 85 requests/minute per IP -
   comfortably met because every term is cached for 30 days.
   https://medlineplus.gov/about/developers/webservices/
2. Google Gemini with Google Search grounding (only when GEMINI_API_KEY is set)
   - a structured, plain-language summary (overview, possible causes, associated
   symptoms, warning signs, next steps) with the web citations it used.

Privacy: only a short medical TERM is ever sent (a symptom name or a phrase the
AI flagged as an unrecognised symptom) - never the patient's description, name
or any other identifying information.
"""
import html
import json
import logging
import re
from datetime import timedelta

import requests
from defusedxml import ElementTree
from flask import current_app, has_app_context

from ..extensions import db
from ..models import MedicalReference
from . import gemini_config

logger = logging.getLogger(__name__)

CACHE_TTL = timedelta(days=30)
MAX_TERM_LENGTH = 80
MEDLINEPLUS_URL = "https://wsearch.nlm.nih.gov/ws/query"
MEDLINEPLUS_TIMEOUT = 8

PROMPT = """You are a medical information lookup assistant for a healthcare application.

Look up general, educational medical information about the symptom or complaint
the patient mentioned: "{term}".

Search authoritative patient-information sources (MedlinePlus, WHO, NHS,
CDC, Mayo Clinic and similar) and answer with:

- overview: 2-4 plain-language sentences describing what this symptom usually is.
- possible_causes: 3-6 common, general causes (educational, not personalized).
- associated_symptoms: symptoms that often occur together with it.
- warning_signs: signs that require urgent medical attention. Be conservative.
- next_steps: safe, general next steps (self-care limits, when to see a doctor).

STRICT RULES:
1. This is preliminary information, NOT a diagnosis for a specific patient.
2. Never suggest specific medicines, doses or treatments.
3. If the symptom may indicate an emergency, say so clearly in warning_signs.
4. Do not invent facts; if sources are unclear, keep statements general.
5. Return ONLY a JSON object with exactly these keys: overview, possible_causes,
   associated_symptoms, warning_signs, next_steps. All values are arrays of
   strings except overview, which is a string.
"""


def _clean_term(term):
    term = re.sub(r"\s+", " ", str(term or "")).strip().strip(".,;:!?")
    if len(term) > MAX_TERM_LENGTH:
        term = term[:MAX_TERM_LENGTH].rstrip()
    return term


def _plain(fragment, limit=600):
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def _medlineplus_enabled():
    return has_app_context() and current_app.config.get("MEDLINEPLUS_ENABLED", True)


def search_medlineplus(term, retmax=3):
    """[{title, url, summary, publisher}] from MedlinePlus health topics (may be empty)."""
    resp = requests.get(MEDLINEPLUS_URL, params={"db": "healthTopics", "term": term, "retmax": retmax},
                        timeout=MEDLINEPLUS_TIMEOUT, headers={"User-Agent": "HealthBridge/1.0 (patient education lookup)"})
    resp.raise_for_status()
    root = ElementTree.fromstring(resp.content)
    topics = []
    for doc in root.iter("document"):
        url = doc.get("url") or ""
        if not url.startswith("https://medlineplus.gov/"):
            continue
        fields = {c.get("name"): (c.text or "") for c in doc.findall("content")}
        title = _plain(fields.get("title"), 120)
        if title:
            topics.append({"title": title, "url": url, "summary": _plain(fields.get("FullSummary") or fields.get("snippet")),
                           "publisher": "MedlinePlus – U.S. National Library of Medicine"})
    return topics[:retmax]


def _parse_reference_json(text):
    """Parse the model reply, tolerating code fences and stray text."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        text = text.rsplit("```", 1)[0].strip()
    try:
        start = text.index("{")
        end = text.rindex("}") + 1
        data = json.loads(text[start:end])
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("overview"), str):
        return None
    clean = {"overview": data["overview"][:1200]}
    for key in ("possible_causes", "associated_symptoms", "warning_signs", "next_steps"):
        value = data.get(key)
        clean[key] = [str(v)[:300] for v in value if isinstance(v, (str, int, float))][:8] if isinstance(value, list) else []
    return clean


def _extract_sources(response):
    """Pull the grounding citations (title + url) the model actually used."""
    sources = []
    try:
        for candidate in getattr(response, "candidates", None) or []:
            meta = getattr(candidate, "grounding_metadata", None)
            for chunk in getattr(meta, "grounding_chunks", None) or []:
                web = getattr(chunk, "web", None)
                uri = getattr(web, "uri", None)
                if uri and uri.startswith("https://"):
                    sources.append({"title": getattr(web, "title", None) or uri, "url": uri})
    except Exception:  # noqa: BLE001 - metadata shape varies by SDK version
        logger.debug("Could not read grounding metadata", exc_info=True)
    seen, unique = set(), []
    for item in sources:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)
    return unique[:8]


def _ai_summary(term):
    """(payload, sources) from Gemini + Google Search grounding, or (None, [])."""
    if not gemini_config.is_configured():
        return None, []
    from google.genai import types

    client = gemini_config.get_client()
    response = client.models.generate_content(
        model=gemini_config.gemini_model_name(),
        contents=PROMPT.format(term=term),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            http_options=types.HttpOptions(timeout=gemini_config.REQUEST_TIMEOUT_MS),
        ),
    )
    payload = _parse_reference_json(getattr(response, "text", None))
    if payload is None:
        logger.warning("Medical reference reply for %r could not be parsed", term)
        return None, []
    return payload, _extract_sources(response)


def get_medical_reference(term, with_ai=True):
    """Return {"term", "payload", "topics", "sources", "cached"} or None when no
    source returned anything (service off, no key, network/API failure).
    with_ai=False skips the Gemini summary (MedlinePlus links only)."""
    term = _clean_term(term)
    if not term or len(term) < 3 or not re.search(r"[a-z]", term, re.I):
        return None

    from sqlalchemy import func as sa_func

    from ..models.base import utcnow

    ref = db.session.execute(
        db.select(MedicalReference).where(sa_func.lower(MedicalReference.term) == term.lower())
    ).scalar_one_or_none()
    fresh = ref is not None and ref.fetched_at and (utcnow() - ref.fetched_at) < CACHE_TTL
    if fresh and (ref.payload.get("overview") or not (with_ai and gemini_config.is_configured())):
        return {"term": ref.term, "payload": ref.payload, "topics": ref.payload.get("medlineplus", []),
                "sources": ref.sources or [], "cached": True}

    topics, payload, ai_sources = [], None, []
    if _medlineplus_enabled():
        try:
            topics = search_medlineplus(term)
        except Exception as error:  # noqa: BLE001 - retrieval must never break an assessment
            logger.warning("MedlinePlus lookup failed for %r: %s", term, error)
    try:
        if with_ai:
            payload, ai_sources = _ai_summary(term)
    except Exception as error:  # noqa: BLE001
        logger.warning("AI medical reference retrieval failed for %r: %s", term, error)

    if not topics and payload is None:
        return None
    payload = dict(payload or {"overview": None, "possible_causes": [], "associated_symptoms": [],
                               "warning_signs": [], "next_steps": []})
    payload["medlineplus"] = topics
    sources = [{"title": t["title"] + " (MedlinePlus)", "url": t["url"]} for t in topics] + \
              [s for s in ai_sources if s["url"] not in {t["url"] for t in topics}]
    try:
        if ref is not None:
            ref.payload, ref.sources, ref.fetched_at = payload, sources, utcnow()
        else:
            ref = MedicalReference(term=term, payload=payload, sources=sources, fetched_at=utcnow())
            db.session.add(ref)
        db.session.commit()
    except Exception:  # noqa: BLE001 - caching is best-effort (e.g. a concurrent insert of the same term)
        db.session.rollback()
        logger.warning("Could not cache medical reference for %r", term, exc_info=True)
    return {"term": term, "payload": payload, "topics": topics, "sources": sources, "cached": False}
