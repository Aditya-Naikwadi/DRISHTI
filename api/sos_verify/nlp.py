"""Multilingual emergency SOS NLP extraction & cross-lingual semantic duplicate detection.

Supports English, Hindi (Devanagari), Marathi (Devanagari), Hinglish (Romanized Hindi/Marathi),
and mixed-language text while preserving original messages untouched.
Handles negation and uncertainty cleanly without ever inventing confidence percentages
or discarding urgent SOS requests.
"""

from __future__ import annotations

import os
import re
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Multilingual emergency concept dictionary (EN + HI + MR + Hinglish)
EMERGENCY_CONCEPTS: dict[str, tuple[str, ...]] = {
    "evacuation": (
        "trapped", "stranded", "stuck", "rescue", "evacuate", "boat", "rooftop", "roof", "terrace",
        "बचाव", "फंसे", "अडकलो", "अडकले", "छत", "छतावर", "टेरेस", "बोट", "नाव", "स्थलांतर",
        "bachao", "bachav", "fanse", "phase", "adaklo", "adakle", "chhat", "terrace", "kisti",
    ),
    "medical_emergency": (
        "medical", "injured", "injury", "bleeding", "ambulance", "doctor", "dialysis", "pregnant",
        "medicine", "unconscious", "chest pain", "sick", "hospital", "insulin", "oxygen",
        "वैद्यकीय", "जखमी", "चिकित्सा", "अॅम्ब्युलन्स", "दवा", "औषध", "घायल", "बीमार", "अस्पताल", "रुग्णालय",
        "ghayal", "bimar", "dawai", "aushadh", "mariz", "zakhmi", "jakhami",
    ),
    "flood_rising": (
        "flood", "water", "submerged", "waterlogging", "rising", "overflow", "entering", "neck deep",
        "पाणी", "पानी", "पूर", "बाढ़", "वाढत", "वाढलं", "बुडाले", "डूब", "जलभराव", "घरात पाणी",
        "pani", "paani", "baadh", "badh", "poor", "pur", "dub", "doob", "gharat", "bhar",
    ),
    "food_water": (
        "food", "ration", "hungry", "starving", "drinking water", "thirsty", "milk", "baby food",
        "अन्न", "भोजन", "जेवण", "खाना", "खाने", "खाण्याची", "राशन", "पिण्याचे पाणी", "पीने का पानी", "भूख", "दूध",
        "khana", "jevan", "anna", "bhook", "bhuk", "pine ka pani", "ration", "doodh",
    ),
    "shelter": (
        "shelter", "camp", "collapsed", "homeless", "school", "temple", "hall", "tarpaulin",
        "निवारा", "आश्रय", "शेल्टर", "कोसळले", "पडले", "घर कोसळले", "टूट गया",
        "niwara", "ashray", "ghar tuta", "padle",
    ),
    "blocked_access": (
        "bridge", "road closed", "blocked", "washed out", "landslide", "cutoff", "cut off", "collapsed bridge",
        "पूल", "पुल", "रस्ता बंद", "रास्ता बंद", "सड़क बंद", "दरड", "तुटला", "डूब गया पुल",
        "pul", "pool", "rasta band", "sadak band", "toot", "tutla", "band hai",
    ),
}

URGENCY_CUES: tuple[str, ...] = (
    "urgent", "emergency", "immediately", "critical", "dying", "drowning", "sos", "help fast",
    "chest deep", "neck deep", "children", "elderly", "infant", "pregnant", "rising fast",
    "तातडीने", "त्वरित", "मदत करा", "मदद", "बचाओ", "धोका", "गंभीर", "तुरंत", "खतरा",
    "turant", "jaldi", "abhi", "madat", "madad", "bachao", "khatra", "serious", "urgent hai",
)

NEGATION_REGEX = re.compile(
    r"(?:\b(?:no|not|never|none|nothing|without|no longer|don't need|do not need|safe now|no need|"
    r"nahi|naahi|nako|mat|nakko|nahin|safe hai|koi nahi)\b|"
    r"नहीं|नाही|नको|गरज नाही|जरूरत नहीं|सुरक्षित|कोई नहीं)",
    re.IGNORECASE,
)

UNCERTAINTY_REGEX = re.compile(
    r"\b(maybe|probably|might|possibly|rumour|rumor|heard|unconfirmed|not sure|uncertain|"
    r"shayad|shakyata|lagta hai|pata nahi|sunne me|"
    r"शायद|कदाचित|अफवा|अंदाज|पक्का नाही)\b",
    re.IGNORECASE,
)

HINGLISH_MARKERS = re.compile(
    r"\b(pani|paani|baadh|badh|fanse|bachao|madad|madat|nahi|nako|naahi|rasta|pul|chhat|"
    r"ghar|log|jaldi|turant|abhi|shayad|khana|jevan|adaklo|gharat|bhar|band|bhai|dada|kaka)\b",
    re.IGNORECASE,
)

TIMESTAMP_REGEX = re.compile(
    r"(\b\d{1,2}:\d{2}\s*(?:AM|PM|IST|UTC|hrs)?\b|\b\d+\s*(?:min|mins|minutes|hr|hrs|hours|taas|ghante)\s*(?:ago|se|pasun)?\b|\b(?:morning|evening|night|sakali|subah|raat)\b)",
    re.IGNORECASE,
)

LOCATION_PHRASE_REGEX = re.compile(
    r"\b(?:near|at|opposite|beside|ward|sector|village|nagar|pada|wadi|chowk|bridge|pul|station|school|mandir|hospital|road|peth|lane|bazar|market)\s+([A-Za-z0-9\-\u0900-\u097F ]{2,32})",
    re.IGNORECASE,
)

HI_UNIQUE_WORDS = re.compile(r"(है|हैं|नहीं|और|में|से|को|पर|किया|गया|बाढ़|बचाओ|अस्पताल|फंसे)")
MR_UNIQUE_WORDS = re.compile(r"(आहे|आहेत|नाही|मध्ये|पासून|वाढलं|अडकलो|अडकले|पाणी|घरात|रस्ता|पूल|मदत|तातडीने)")

# Canonical cross-lingual concept bag for offline multilingual duplicate comparison
CROSS_SCRIPT_CONCEPT_STEMS: dict[str, tuple[str, ...]] = {
    "water": ("water", "flood", "पानी", "पाणी", "बाढ़", "पूर", "pani", "paani", "baadh", "poor"),
    "trapped": ("trapped", "stranded", "stuck", "फंसे", "अडकलो", "अडकले", "fanse", "adaklo", "adakle", "rescue", "bachao", "बचाव"),
    "roof": ("roof", "rooftop", "terrace", "छत", "छतावर", "टेरेस", "chhat", "terrace"),
    "medical": ("medical", "injured", "ambulance", "dialysis", "doctor", "medicine", "वैद्यकीय", "जखमी", "अस्पताल", "घायल", "dawai", "ghayal", "mariz"),
    "food": ("food", "ration", "hungry", "अन्न", "भोजन", "जेवण", "खाना", "khana", "jevan", "ration"),
    "bridge_road": ("bridge", "road", "blocked", "closed", "पूल", "पुल", "रस्ता", "सड़क", "बंद", "pul", "rasta", "band"),
    "elderly_kids": ("children", "child", "baby", "elderly", "pregnant", "muले", "मुले", "लहान", "बच्चे", "बुजुर्ग", "bachhe", "bache", "old"),
}


def detect_language(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return "unknown"
    has_deva = bool(re.search(r"[\u0900-\u097F]", raw))
    has_latin = bool(re.search(r"[A-Za-z]", raw))
    has_hinglish = bool(HINGLISH_MARKERS.search(raw))

    if has_deva and has_latin:
        return "mixed"
    if has_deva:
        mr_hits = len(MR_UNIQUE_WORDS.findall(raw))
        hi_hits = len(HI_UNIQUE_WORDS.findall(raw))
        return "mr" if mr_hits >= hi_hits and mr_hits > 0 else "hi"
    if has_hinglish:
        return "hinglish"
    if has_latin:
        return "en"
    return "unknown"


def _normalize_for_semantic(text: str) -> str:
    """Project English/Hindi/Marathi/Hinglish text into shared concept tokens + preserved normalized text."""
    low = (text or "").lower()
    concepts: list[str] = []
    for cname, kws in CROSS_SCRIPT_CONCEPT_STEMS.items():
        if any(kw in low for kw in kws):
            concepts.append(f"__c_{cname}__")
    # Preserve named entities/landmarks in latin too
    latin_words = re.findall(r"[a-z0-9]{3,}", low)
    return " ".join(concepts + latin_words + [low])


def extract_sos_info(
    message: str,
    *,
    landmark: str | None = None,
    help_type: str | None = None,
    danger_reported: bool = False,
    observed_at: str | None = None,
) -> dict:
    """Extract multilingual emergency metadata with clause-level negation & uncertainty handling."""
    raw = (message or "").strip()
    lang = detect_language(raw)
    clauses = [c.strip() for c in re.split(r"[.,;!?।\n]+|(?:\band\b|\baani\b|\bआणि\b|\baur\b|\bऔर\b)", raw.lower()) if c.strip()]

    extracted_types: list[str] = []
    negated_types: list[str] = []
    requirements: list[str] = []

    for cat, kws in EMERGENCY_CONCEPTS.items():
        pos_hit = False
        neg_hit = False
        for cl in clauses:
            if any(kw in cl for kw in kws):
                if NEGATION_REGEX.search(cl):
                    neg_hit = True
                else:
                    pos_hit = True
        if pos_hit:
            extracted_types.append(cat)
        elif neg_hit:
            negated_types.append(cat)

    req_map = {
        "evacuation": "boat_or_evacuation_team",
        "medical_emergency": "ambulance_or_medical_aid",
        "flood_rising": "water_level_assessment",
        "food_water": "food_and_drinking_water",
        "shelter": "emergency_shelter_space",
        "blocked_access": "route_clearance_check",
    }
    for et in extracted_types:
        if req_map.get(et):
            requirements.append(req_map[et])
    if help_type and help_type not in requirements:
        requirements.append(help_type)

    # Urgency cues (ignoring negated urgency words)
    urgency_hits = []
    for cl in clauses:
        if any(cue in cl for cue in URGENCY_CUES) and not NEGATION_REGEX.search(cl):
            urgency_hits.append(cl[:80])

    # Explicit uncertainty flags
    uncertainty_hits = UNCERTAINTY_REGEX.findall(raw)

    # Reported location hints
    loc_hints: list[str] = []
    if landmark and landmark.strip():
        loc_hints.append(landmark.strip())
    for m in LOCATION_PHRASE_REGEX.finditer(raw):
        phrase = m.group(0).strip()
        if phrase and phrase not in loc_hints:
            loc_hints.append(phrase[:64])

    ts_mentions = [str(m).strip() for m in TIMESTAMP_REGEX.findall(raw)]

    # Determine operational urgency independently of verification!
    if danger_reported or "medical_emergency" in extracted_types or ("evacuation" in extracted_types and urgency_hits):
        urgency = "critical"
    elif urgency_hits or "evacuation" in extracted_types or "flood_rising" in extracted_types:
        urgency = "high"
    elif extracted_types:
        urgency = "medium"
    else:
        urgency = "high" if danger_reported else "medium"

    return {
        "original_message": raw,
        "detected_language": lang,
        "emergency_types": extracted_types,
        "negations_detected": negated_types,
        "assistance_requirements": requirements,
        "reported_location": loc_hints[0] if loc_hints else None,
        "location_hints": loc_hints,
        "urgency": urgency,
        "urgency_indicators": urgency_hits[:5],
        "uncertainty_flags": [u.lower() for u in uncertainty_hits[:5]],
        "extracted_timestamps": ts_mentions,
        "observed_at": observed_at,
    }


def semantic_similarity_score(text_a: str, text_b: str) -> float:
    """Compute cross-lingual similarity (0..1) using concept stems + TF-IDF char_wb + optional local SentenceTransformer."""
    na = _normalize_for_semantic(text_a)
    nb = _normalize_for_semantic(text_b)
    if not na.strip() or not nb.strip():
        return 0.0

    # Concept Jaccard across EN/HI/MR/Hinglish
    ca = set(re.findall(r"__c_[a-z_]+__", na))
    cb = set(re.findall(r"__c_[a-z_]+__", nb))
    concept_sim = (len(ca & cb) / len(ca | cb)) if (ca and cb) else 0.0

    # Optional offline SentenceTransformer if path configured locally (never downloads online!)
    st_model_path = os.environ.get("DRISHTI_LOCAL_ST_MODEL", "").strip()
    if st_model_path:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore

            model = SentenceTransformer(st_model_path, local_files_only=True)
            embs = model.encode([text_a, text_b], normalize_embeddings=True)
            st_sim = float(max(0.0, min(1.0, float(embs[0] @ embs[1]))))
            return round(max(st_sim, concept_sim * 0.85), 3)
        except Exception:
            pass

    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5))
    mat = vec.fit_transform([na, nb])
    char_sim = float(cosine_similarity(mat[0:1], mat[1:2])[0, 0])
    # Blend cross-script concept similarity with character n-gram similarity
    combined = max(char_sim, 0.55 * concept_sim + 0.45 * char_sim) if ca & cb else char_sim
    return round(min(1.0, max(0.0, combined)), 3)
