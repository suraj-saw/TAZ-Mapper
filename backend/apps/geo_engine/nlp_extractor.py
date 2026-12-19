"""NLP-based geographical entity extraction for Indian OD location descriptions.

Combines:
1. Optional libpostal address parsing (when ENABLE_LIBPOSTAL=true and installed).
2. Optional spaCy NER (en_core_web_sm by default, gracefully falls back if missing).
3. Structured Indian spatial-relation & entity-type rules (English + common Hindi/Hinglish).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .normalizer import (
    detect_state,
    extract_pincode,
    normalize_text,
    split_address_segments,
    strip_country_suffix,
)

logger = logging.getLogger(__name__)

# Spatial relation prefixes in English and common Hinglish transliterations
SPATIAL_RELATIONS: List[tuple[str, str]] = [
    (r"^(?:just\s+)?opposite\s+(?:to\s+|of\s+)?", "opposite"),
    (r"^(?:right\s+)?behind\s+(?:the\s+)?", "behind"),
    (r"^(?:right\s+)?beside\s+(?:the\s+)?", "beside"),
    (r"^adjacent\s+(?:to\s+)?(?:the\s+)?", "adjacent"),
    (r"^next\s+(?:to\s+)?(?:the\s+)?", "adjacent"),
    (r"^(?:very\s+)?near\s+(?:to\s+|by\s+)?(?:the\s+)?", "near"),
    (r"^close\s+(?:to\s+)?(?:the\s+)?", "near"),
    (r"^in\s+front\s+of\s+(?:the\s+)?", "opposite"),
    (r"^across\s+(?:from\s+)?(?:the\s+)?", "opposite"),
    (r"^towards\s+(?:the\s+)?", "towards"),
    (r"^inside\s+(?:the\s+)?", "inside"),
    (r"^outside\s+(?:the\s+)?", "outside"),
    (r"^at\s+(?:the\s+)?", "at"),
    # Hindi/Hinglish spatial prepositions (prefix or suffix)
    (r"^ke\s+paas\s+", "near"),
    (r"^ke\s+samne\s+", "opposite"),
    (r"^ke\s+peeche\s+", "behind"),
]

# Entity type detection keywords (ordered from most specific to broader)
ENTITY_TYPE_PATTERNS: List[tuple[str, List[str]]] = [
    ("railway_station", [r"\brailway\s+station\b", r"\bmetro\s+station\b", r"\btrain\s+station\b", r"\bjunction\b", r"\bstation\b"]),
    ("airport", [r"\bairport\b", r"\baerodrome\b", r"\bterminal\s+\d+\b"]),
    ("bus_stand", [r"\bbus\s+stand\b", r"\bbus\s+station\b", r"\bbus\s+terminal\b", r"\bbus\s+depot\b", r"\bisbt\b", r"\bgsrtc\b", r"\bmsrtc\b"]),
    ("mall", [r"\bmall\b", r"\bshopping\s+cent(?:re|er)\b", r"\bplaza\b", r"\bcomplex\b"]),
    ("hospital", [r"\bhospital\b", r"\bmedical\s+college\b", r"\bclinic\b", r"\bnursing\s+home\b", r"\baiims\b"]),
    ("road", [r"\broad\b", r"\bmarg\b", r"\bhighway\b", r"\bexpressway\b", r"\bstreet\b", r"\blane\b", r"\bavenue\b", r"\bflyover\b", r"\bbridge\b", r"\bring\s+road\b", r"\bnh\s*\d+\b", r"\bsh\s*\d+\b"]),
    ("landmark", [r"\btemple\b", r"\bmandir\b", r"\bmosque\b", r"\bmasjid\b", r"\bchurch\b", r"\bgurudwara\b", r"\bfort\b", r"\bgarden\b", r"\bpark\b", r"\blibrary\b", r"\buniversity\b", r"\bcollege\b", r"\bschool\b", r"\bchowk\b", r"\bcircle\b", r"\bgate\b", r"\bstadium\b", r"\bhotel\b", r"\bmarket\b", r"\bbazaar\b"]),
    ("locality", [r"\bgam\b", r"\bgaon\b", r"\bgram\b", r"\bnagar\b", r"\bcolony\b", r"\bsector\b", r"\bsociety\b", r"\bphase\b", r"\bextension\b", r"\bward\b", r"\btownship\b", r"\bvihar\b", r"\bpuram\b", r"\babad\b", r"\bpark\b", r"\bpur\b"]),
]


@dataclass
class ExtractedLocation:
    raw_text: str
    normalized_text: str
    relation: Optional[str] = None
    place_name: str = ""
    entity_type: str = "unknown"
    locality: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    cleaned_query: str = ""
    extraction_method: str = "rules_fallback"
    spacy_entities: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return {
            "raw_text": self.raw_text,
            "normalized_text": self.normalized_text,
            "relation": self.relation,
            "place_name": self.place_name,
            "entity_type": self.entity_type,
            "locality": self.locality,
            "city": self.city,
            "state": self.state,
            "pincode": self.pincode,
            "cleaned_query": self.cleaned_query,
            "extraction_method": self.extraction_method,
            "spacy_entities": self.spacy_entities,
        }


class LocationNLPExtractor:
    """Lazy-loading NLP extractor combining spaCy, optional libpostal, and Indian heuristics."""

    _spacy_nlp = None
    _spacy_attempted = False
    _libpostal_parse = None
    _libpostal_attempted = False

    def __init__(self, spacy_model: str = "en_core_web_sm", enable_libpostal: bool = False):
        self.spacy_model = spacy_model
        self.enable_libpostal = enable_libpostal

    def _get_spacy(self):
        if not self.__class__._spacy_attempted:
            self.__class__._spacy_attempted = True
            try:
                import spacy  # type: ignore

                self.__class__._spacy_nlp = spacy.load(self.spacy_model)
                logger.info("Loaded spaCy model: %s", self.spacy_model)
            except Exception as exc:
                logger.warning("spaCy model '%s' unavailable (%s); using rule-based extractor.", self.spacy_model, exc)
                self.__class__._spacy_nlp = None
        return self.__class__._spacy_nlp

    def _get_libpostal(self):
        if not self.enable_libpostal:
            return None
        if not self.__class__._libpostal_attempted:
            self.__class__._libpostal_attempted = True
            try:
                from postal.parser import parse_address  # type: ignore

                self.__class__._libpostal_parse = parse_address
                logger.info("Loaded libpostal parser.")
            except Exception as exc:
                logger.warning("libpostal unavailable (%s); skipping.", exc)
                self.__class__._libpostal_parse = None
        return self.__class__._libpostal_parse

    def detect_relation(self, text: str) -> tuple[Optional[str], str]:
        """Strip leading spatial relation phrases and return (relation, remainder)."""
        cleaned = text.strip()
        for pattern, relation in SPATIAL_RELATIONS:
            match = re.match(pattern, cleaned, flags=re.IGNORECASE)
            if match:
                return relation, cleaned[match.end():].strip(" ,")
        return None, cleaned

    def detect_entity_type(self, text: str) -> str:
        """Infer geographical entity type from normalized place text."""
        lowered = text.lower()
        for entity_type, patterns in ENTITY_TYPE_PATTERNS:
            for pattern in patterns:
                if re.search(pattern, lowered):
                    return entity_type
        return "locality" if len(lowered.split()) <= 3 else "unknown"

    def extract(
        self,
        raw_text: str,
        context_city: Optional[str] = None,
        context_state: Optional[str] = None,
    ) -> ExtractedLocation:
        """Extract structured geographical entities from an informal Indian location string."""
        raw = str(raw_text or "").strip()
        # Capture parenthesized locality hint before normalize_text strips parentheses
        # e.g. "Ashapuri Society (Udhna)" -> base="Ashapuri Society", paren_hint="Udhna"
        paren_hint: Optional[str] = None
        paren_match = re.search(r"\(([^()]{2,60})\)\s*$", raw)
        raw_for_norm = raw
        if paren_match:
            hint_text = paren_match.group(1).strip()
            if hint_text and not hint_text.isdigit():
                paren_hint = normalize_text(hint_text)
                raw_for_norm = raw[:paren_match.start()].strip(" ,-")

        norm_no_country, _ = strip_country_suffix(raw_for_norm)
        result = ExtractedLocation(raw_text=raw, normalized_text=norm_no_country)

        if not norm_no_country:
            if paren_hint:
                result.normalized_text = paren_hint
                norm_no_country = paren_hint
            else:
                return result

        # Extract PIN code first
        pincode = extract_pincode(norm_no_country)
        if pincode:
            result.pincode = pincode
            norm_no_country = re.sub(r"\b" + re.escape(pincode) + r"\b", "", norm_no_country).strip(" ,-")

        # Extract spatial relation from full text
        relation, without_rel = self.detect_relation(norm_no_country)
        result.relation = relation

        # Split into comma-delimited segments: e.g. "dumas road, surat, gujarat"
        segments = split_address_segments(without_rel)
        methods = ["rules"]

        # Optional libpostal parsing
        parse_address = self._get_libpostal()
        if parse_address:
            try:
                parsed = parse_address(without_rel)
                methods.insert(0, "libpostal")
                for value, label in parsed:
                    if label == "city" and not result.city:
                        result.city = value.title()
                    elif label == "state" and not result.state:
                        result.state = value.title()
                    elif label in ("suburb", "city_district", "neighbourhood") and not result.locality:
                        result.locality = value.title()
                    elif label in ("road", "house") and not result.place_name:
                        result.place_name = value.title()
            except Exception as exc:
                logger.debug("libpostal parse failed for '%s': %s", raw, exc)

        # Optional spaCy NER enrichment
        nlp = self._get_spacy()
        if nlp:
            try:
                doc = nlp(raw)
                methods.insert(0, "spacy")
                result.spacy_entities = [
                    {"text": ent.text, "label": ent.label_}
                    for ent in doc.ents
                    if ent.label_ in ("GPE", "LOC", "FAC", "ORG")
                ]
            except Exception as exc:
                logger.debug("spaCy NER failed for '%s': %s", raw, exc)

        # Detect state from segments (usually trailing segment)
        remaining_segments: List[str] = []
        for seg in segments:
            detected_state = detect_state(seg)
            if detected_state and not result.state:
                result.state = detected_state
            else:
                remaining_segments.append(seg)

        # Assign place_name / locality / city from remaining comma segments
        if remaining_segments:
            if not result.place_name:
                result.place_name = remaining_segments[0].title()
            if len(remaining_segments) == 2:
                seg2 = remaining_segments[1].title()
                # If a dataset/user context_city is set and segment 2 is NOT that city,
                # segment 2 is usually a parent locality (e.g. "Satyanagar Society, Udhna" in Surat),
                # NOT a different city name.
                if context_city and seg2.lower() != context_city.strip().lower():
                    if not result.locality:
                        result.locality = seg2
                elif not result.city:
                    result.city = seg2
            elif len(remaining_segments) >= 3:
                if not result.locality:
                    result.locality = remaining_segments[1].title()
                if not result.city:
                    result.city = remaining_segments[-1].title()

        # Apply parenthesized hint as locality (or city if it matches context_city)
        if paren_hint and not result.locality:
            if context_city and paren_hint.lower() == context_city.strip().lower():
                result.city = context_city.strip().title()
            else:
                result.locality = paren_hint.title()

        # Apply user/dataset geographical context when not explicitly specified
        if not result.city and context_city:
            result.city = context_city.strip().title()
        if not result.state and context_state:
            result.state = context_state.strip().title()

        # Detect entity type primarily from place_name, fallback to full phrase
        primary_type = self.detect_entity_type(result.place_name or without_rel)
        if primary_type == "unknown":
            primary_type = self.detect_entity_type(without_rel)
        result.entity_type = primary_type

        # Build cleaned geocoding query string
        query_parts = [result.place_name]
        if result.locality and result.locality.lower() != result.place_name.lower():
            query_parts.append(result.locality)
        if result.city and result.city.lower() not in (result.place_name.lower(), (result.locality or "").lower()):
            query_parts.append(result.city)
        if result.state:
            query_parts.append(result.state)
        result.cleaned_query = ", ".join(p for p in query_parts if p)

        result.extraction_method = "+".join(dict.fromkeys(methods))
        return result
