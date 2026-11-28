"""
Free-text symptom assessment.

Pipeline (documented in README -> "Symptom assessment method"):
  1. normalise text, split into clauses
  2. symptom recognition  - exact phrase matching against the symptom vocabulary,
                            then fuzzy matching of the remaining words with a
                            character n-gram TF-IDF model (pure Python port of scikit-learn's char_wb TF-IDF) so that
                            misspellings such as "headach" are still understood
  3. negation handling    - "no fever", "without vomiting" are recorded as absent
  4. emergency red flags  - rule based, evaluated first, can never be down-graded
  5. condition matching   - overlap between recognised symptoms and the knowledge
                            base; a condition is listed only when its core
                            symptoms are present. No probabilities are produced.
  6. risk classification  - Low / Moderate / High / Urgent from red flags,
                            severity, course, duration and medical background
The output is preliminary guidance, never a diagnosis, and never medication advice.
"""
import re
from difflib import SequenceMatcher
from functools import lru_cache

from ..data import symptom_knowledge as kb
from .text_similarity import CharTfidf

ENGINE_VERSION = kb.KB_VERSION
RISK_ORDER = {"Low": 0, "Moderate": 1, "High": 2, "Urgent": 3}
ONSET_OPTIONS = ["Today", "Yesterday", "A few days ago", "A week ago", "More than a week ago", "Other"]
SEVERITY_OPTIONS = ["Mild", "Moderate", "Severe"]
PROGRESSION_OPTIONS = ["Getting better", "Staying the same", "Getting worse", "Come and go"]
BEFORE_OPTIONS = ["Yes", "No", "Not sure"]

NEGATORS = r"(?:no|not|without|never|denies|deny|don'?t have|do not have|doesn'?t have|didn'?t have|haven'?t (?:had|got)|have not had|no longer(?: have)?|free of|isn'?t|aren'?t|wasn'?t|neither|nor)"
NEG_RE = re.compile(rf"\b{NEGATORS}\b(?:\s+[\w'-]+){{0,5}}\s*$")
SCOPE_BREAK = re.compile(r"[.;!?\n]|\b(?:but|however|though|although|except|yet|i have|i've|i am|i'm|i feel|i also|and i|also have|there is)\b")
STOPWORDS = set("""a an the and or of in on at to for with my i me is am are was were be been have has had having it its this that
these those some any very really quite bit little lot lots since from about last past days day weeks week months month hours hour
today yesterday morning night evening feel feeling felt getting get got bad badly also just now still when while after before
experiencing experience suffering suffer symptoms symptom problem problems issue issues keep keeps kept been since two three four
five six seven one few couple several like there then than so too more less much many all over under up down out off again
constant constantly mild moderate severe slight slightly worse better same started start starts began come comes goes go
pain ache aches hurts hurt sore painful""".split())
WORD_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "couple": 2, "few": 3, "several": 4}
UNIT_DAYS = {"hour": 1 / 24, "hr": 1 / 24, "day": 1, "week": 7, "wk": 7, "month": 30, "year": 365}
DURATION_RE = re.compile(r"\b(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|few|couple|several)\s*(?:of\s+)?"
                         r"(hour|hr|day|week|wk|month|year)s?\b")
STRONG_WORDS = re.compile(r"\b(unbearable|excruciating|worst|agonising|agonizing|intense|extreme(ly)?|terrible|"
                          r"severe(ly)?|very bad|really bad|can'?t (stand|bear|walk|move))\b")


def normalise(text):
    text = (text or "").lower()
    text = text.replace("’", "'").replace("`", "'")
    text = re.sub(r"[^\w\s'.,;!?°/-]", " ", text)
    return re.sub(r"[ \t]+", " ", text).strip()


@lru_cache(maxsize=1)
def _lexicon():
    """[(phrase, symptom_id)] longest first, the compiled regexes and the fuzzy model."""
    pairs = sorted(((p.lower(), sid) for sid, (_, phrases) in kb.SYMPTOMS.items() for p in phrases),
                   key=lambda x: -len(x[0]))
    compiled = [(re.compile(r"(?<![\w])" + re.escape(p).replace(r"\ ", r"\s+") + r"(?:s|es)?(?![\w])"), p, sid)
                for p, sid in pairs]
    phrases = [p for p, _ in pairs]
    return pairs, compiled, CharTfidf(phrases)


def is_negated(text, start):
    """True when a negation word governs the text position `start` (same clause)."""
    window = text[max(0, start - 70):start]
    breaks = list(SCOPE_BREAK.finditer(window))
    if breaks:
        window = window[breaks[-1].end():]
    # allow a comma-separated list after one negator: "no fever, cough or cold"
    return bool(NEG_RE.search(window.replace(",", " ").replace(" or ", " ").replace(" and ", " ")))


def extract_symptoms(description):
    """Return (present, negated, leftover_words). present/negated: {symptom_id: matched_text}."""
    text = normalise(description)
    pairs, compiled, tfidf = _lexicon()
    present, negated = {}, {}
    mask = list(text)

    def record(sid, matched, start):
        target = negated if is_negated(text, start) else present
        target.setdefault(sid, matched)

    for rx, phrase, sid in compiled:
        for m in rx.finditer("".join(mask)):
            record(sid, m.group(0), m.start())
            for i in range(m.start(), m.end()):
                mask[i] = "#"

    # fuzzy pass over what is left (handles typos / spelling variants)
    residual = "".join(mask)
    leftovers = []
    for clause_match in re.finditer(r"[^.,;!?#\n]+", residual):
        words = [(w.group(0), clause_match.start() + w.start()) for w in re.finditer(r"[a-z']+", clause_match.group(0))]
        used = set()
        for n in (3, 2, 1):
            for i in range(len(words) - n + 1):
                if any(j in used for j in range(i, i + n)):
                    continue
                gram_words = [w for w, _ in words[i:i + n]]
                if n == 1 and (gram_words[0] in STOPWORDS or len(gram_words[0]) < 5):
                    continue
                if gram_words[0] in STOPWORDS and n > 1 and all(w in STOPWORDS for w in gram_words):
                    continue
                gram = " ".join(gram_words)
                best, sim = tfidf.best(gram)
                cand, sid = pairs[best]
                if len(cand.split()) != n:
                    continue
                ratio = SequenceMatcher(None, gram, cand).ratio()
                if sim >= 0.62 and ratio >= 0.84 and gram[0] == cand[0]:
                    record(sid, gram, words[i][1])
                    used.update(range(i, i + n))
        leftovers += [w for k, (w, _) in enumerate(words) if k not in used and w not in STOPWORDS and len(w) > 3]

    for sid in list(present):
        for implied in kb.IMPLIES.get(sid, []):
            present.setdefault(implied, present[sid])
    for sid in list(negated):
        if sid in present:
            del negated[sid]
    return present, negated, leftovers


def parse_duration_days(*texts):
    best = None
    for t in texts:
        for m in DURATION_RE.finditer(normalise(t)):
            qty = int(m.group(1)) if m.group(1).isdigit() else WORD_NUM.get(m.group(1), 1)
            days = qty * UNIT_DAYS[m.group(2)]
            best = days if best is None else max(best, days)
    return best


def _raise(current, level):
    return level if RISK_ORDER[level] > RISK_ORDER[current] else current


def detect_red_flags(text, present, severity):
    flags = []
    for rule in kb.RED_FLAGS:
        fired = False
        if "symptoms" in rule and all(s in present for s in rule["symptoms"]):
            fired = True
        if not fired and "regex" in rule:
            for m in re.finditer(rule["regex"], text):
                if not is_negated(text, m.start()):
                    fired = True
                    break
        if fired:
            flags.append({"label": rule["label"], "level": rule["level"], "guidance": rule["guidance"]})
    if "shortness_of_breath" in present and severity == "Severe":
        flags.append({"label": "Severe shortness of breath", "level": "Urgent",
                      "guidance": "Severe breathlessness is an emergency. Call 112 now."})
    if "abdominal_pain" in present and severity == "Severe":
        flags.append({"label": "Severe abdominal pain", "level": "High",
                      "guidance": "Severe abdominal pain needs prompt medical evaluation."})
    if "palpitations" in present and ("dizziness" in present or "shortness_of_breath" in present):
        flags.append({"label": "Palpitations with dizziness or breathlessness", "level": "High",
                      "guidance": "This combination should be assessed by a doctor promptly."})
    return flags


def match_conditions(present, limit=5):
    results = []
    for name, explanation, core, supporting, minimum, caution, source in kb.CONDITIONS:
        core_hit = [s for s in core if s in present]
        sup_hit = [s for s in supporting if s in present]
        if not core_hit or len(core_hit) + len(sup_hit) < minimum:
            continue
        score = 2 * len(core_hit) + len(sup_hit) + len(core_hit) / len(core)
        results.append((score, {
            "condition_name": name, "explanation": explanation, "caution": caution,
            "matched_symptoms": [kb.SYMPTOMS[s][0] for s in core_hit + sup_hit],
            "source": kb.SOURCES[source],
        }))
    results.sort(key=lambda r: -r[0])
    return [r for _, r in results[:limit]]


def background_factors(conditions="", medications="", history="", age=None):
    blob = normalise(" . ".join([conditions or "", medications or "", history or ""]))
    found = []
    for label, rx in kb.BACKGROUND_FACTORS:
        m = re.search(rx, blob)
        if m and not is_negated(blob, m.start()):
            found.append(label)
    if age is not None and age >= 65:
        found.append("age 65 or over")
    return found


def assess(description, onset=None, duration=None, severity=None, progression=None, experienced_before=None,
           conditions=None, medications=None, allergies=None, history=None, age=None):
    """Run the full assessment and return a plain dict ready to be stored."""
    text = normalise(description)
    present, negated, leftovers = extract_symptoms(description)
    if severity not in SEVERITY_OPTIONS:
        severity = None
    reasons = []
    eff_severity = severity
    m = STRONG_WORDS.search(text)
    if m and not is_negated(text, m.start()) and severity != "Severe":
        eff_severity = "Severe"
        reasons.append("Your description uses words that suggest severe symptoms.")

    flags = detect_red_flags(text, present, eff_severity)
    days = parse_duration_days(description, duration or "")
    if days is None:
        days = {"Today": 0.5, "Yesterday": 1, "A few days ago": 3, "A week ago": 7, "More than a week ago": 10}.get(onset)
    if "fever" in present and days is not None and days >= 7:
        flags.append({"label": "Fever lasting a week or more", "level": "High",
                      "guidance": "A fever that lasts a week or longer needs medical evaluation and tests."})

    risk = "Low"
    for f in flags:
        risk = _raise(risk, f["level"])
        reasons.append(f"Warning sign: {f['label']}.")
    if eff_severity == "Severe":
        risk = _raise(risk, "High")
        reasons.append("You rated your symptoms as severe." if severity == "Severe" else "Symptoms appear severe.")
    elif eff_severity == "Moderate":
        risk = _raise(risk, "Moderate")
        reasons.append("You rated your symptoms as moderate.")
    if progression == "Getting worse":
        risk = _raise(risk, "Moderate")
        reasons.append("Your symptoms are getting worse.")
        if days is not None and days >= 7:
            risk = _raise(risk, "High")
            reasons.append("Symptoms have been worsening for a week or more.")
    if days is not None and days >= 14:
        risk = _raise(risk, "Moderate")
        reasons.append("Symptoms have lasted two weeks or longer.")
    factors = background_factors(conditions, medications, history, age)
    if factors and (present or not text == ""):
        risk = _raise(risk, "Moderate")
        reasons.append("Your medical background (" + ", ".join(factors) + ") means symptoms deserve earlier review.")
    if len(present) >= 5:
        risk = _raise(risk, "Moderate")
        reasons.append("You reported several different symptoms.")

    uncertain = not present and not flags
    matches = [] if uncertain else match_conditions(present)
    if uncertain:
        risk = _raise(risk, "Moderate")
        reasons.append("The description could not be matched to symptoms this tool knows, so it cannot judge the risk reliably.")

    recs = list(kb.RECOMMENDATIONS[risk])
    for f in flags:
        if f["guidance"] not in recs:
            recs.insert(0, f["guidance"])
    if uncertain:
        recs.insert(0, "We could not confidently understand your symptoms. Please have them evaluated by a healthcare professional.")
    if medications:
        recs.append("Keep taking your regular medicines as prescribed and do not change them without your doctor's advice.")
    if allergies:
        recs.append("Tell any clinician you see about your known allergies.")

    return {
        "risk_level": risk,
        "is_uncertain": uncertain,
        "recognized_symptoms": [{"id": s, "label": kb.SYMPTOMS[s][0], "matched_text": t} for s, t in present.items()],
        "negated_symptoms": [{"id": s, "label": kb.SYMPTOMS[s][0]} for s in negated],
        "unrecognized_terms": sorted(set(leftovers))[:15],
        "red_flags": flags,
        "risk_reasons": reasons or ["No warning signs were detected in what you described."],
        "recommendations": recs,
        "conditions": matches,
        "duration_days": days,
        "engine_version": ENGINE_VERSION,
    }
