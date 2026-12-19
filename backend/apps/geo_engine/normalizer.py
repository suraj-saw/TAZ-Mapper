"""Indian geographical name & address normalization utilities."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

# Common Indian address abbreviations -> canonical forms
ABBREVIATION_MAP: Dict[str, str] = {
    r"\brd\b\.?": "road",
    r"\bstn\b\.?": "station",
    r"\brly\b\.?": "railway",
    r"\brlwy\b\.?": "railway",
    r"\bopp\b\.?": "opposite",
    r"\bnr\b\.?": "near",
    r"\bb/h\b\.?": "behind",
    r"\bbeh\b\.?": "behind",
    r"\badj\b\.?": "adjacent",
    r"\bbes\b\.?": "beside",
    r"\bhosp\b\.?": "hospital",
    r"\bmkt\b\.?": "market",
    r"\bextn\b\.?": "extension",
    r"\bext\b\.?": "extension",
    r"\bsec\b\.?": "sector",
    r"\bdist\b\.?": "district",
    r"\bjn\b\.?": "junction",
    r"\bjct\b\.?": "junction",
    r"\bapt\b\.?": "apartment",
    r"\bapts\b\.?": "apartments",
    r"\bbldg\b\.?": "building",
    r"\bsoc\b\.?": "society",
    r"\bchsl\b\.?": "housing society",
    r"\bindl\b\.?": "industrial",
    r"\bmgmt\b\.?": "management",
    r"\buniv\b\.?": "university",
    r"\bcoll\b\.?": "college",
    r"\binst\b\.?": "institute",
    r"\bgovt\b\.?": "government",
    r"\bmuni\b\.?": "municipal",
    r"\bnagar\b": "nagar",
    r"\bngr\b\.?": "nagar",
    r"\bpur\b\.?": "pur",
    r"\bgam\b": "gam",
    r"\bgaon\b": "gaon",
    r"\bgram\b": "gram",
    r"\bph\b\.?": "phase",
    r"\bblk\b\.?": "block",
    r"\bflr\b\.?": "floor",
    r"\bst\b\.?": "street",
    r"\bave\b\.?": "avenue",
    r"\bblvd\b\.?": "boulevard",
    r"\bln\b\.?": "lane",
    r"\bsq\b\.?": "square",
    r"\bcir\b\.?": "circle",
    r"\bchwk\b\.?": "chowk",
    r"\bmg\b\.?": "mahatma gandhi",
    r"\bnh\b\.?": "national highway",
    r"\bsh\b\.?": "state highway",
}

# Indian states & UTs for administrative context detection
INDIAN_STATES: Dict[str, str] = {
    "andhra pradesh": "Andhra Pradesh",
    "arunachal pradesh": "Arunachal Pradesh",
    "assam": "Assam",
    "bihar": "Bihar",
    "chhattisgarh": "Chhattisgarh",
    "goa": "Goa",
    "gujarat": "Gujarat",
    "gujrat": "Gujarat",
    "guj": "Gujarat",
    "haryana": "Haryana",
    "himachal pradesh": "Himachal Pradesh",
    "jharkhand": "Jharkhand",
    "karnataka": "Karnataka",
    "kerala": "Kerala",
    "madhya pradesh": "Madhya Pradesh",
    "mp": "Madhya Pradesh",
    "maharashtra": "Maharashtra",
    "mh": "Maharashtra",
    "manipur": "Manipur",
    "meghalaya": "Meghalaya",
    "mizoram": "Mizoram",
    "nagaland": "Nagaland",
    "odisha": "Odisha",
    "orissa": "Odisha",
    "punjab": "Punjab",
    "rajasthan": "Rajasthan",
    "sikkim": "Sikkim",
    "tamil nadu": "Tamil Nadu",
    "tamilnadu": "Tamil Nadu",
    "tn": "Tamil Nadu",
    "telangana": "Telangana",
    "tripura": "Tripura",
    "uttar pradesh": "Uttar Pradesh",
    "up": "Uttar Pradesh",
    "uttarakhand": "Uttarakhand",
    "uttaranchal": "Uttarakhand",
    "west bengal": "West Bengal",
    "wb": "West Bengal",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "nct of delhi": "Delhi",
    "chandigarh": "Chandigarh",
    "puducherry": "Puducherry",
    "pondicherry": "Puducherry",
    "jammu and kashmir": "Jammu and Kashmir",
    "ladakh": "Ladakh",
    "dadra and nagar haveli": "Dadra and Nagar Haveli and Daman and Diu",
    "daman and diu": "Dadra and Nagar Haveli and Daman and Diu",
    "lakshadweep": "Lakshadweep",
    "andaman and nicobar": "Andaman and Nicobar Islands",
}

PINCODE_REGEX = re.compile(r"\b([1-9][0-9]{5})\b")
MULTISPACE_REGEX = re.compile(r"\s+")
PUNCT_CLEAN_REGEX = re.compile(r"[^\w\s,/&-]", re.UNICODE)


def normalize_text(text: Optional[str]) -> str:
    """Normalize an Indian location string for deduplication, caching, and matching."""
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", str(text)).strip().lower()
    # Replace common separators with spaces/commas cleanly
    value = value.replace("\u2013", "-").replace("\u2014", "-").replace("|", ",")
    value = value.replace("(", " ").replace(")", " ")
    # Expand abbreviations before stripping punctuation like b/h or dots
    for pattern, replacement in ABBREVIATION_MAP.items():
        value = re.sub(pattern, replacement, value, flags=re.IGNORECASE)
    value = PUNCT_CLEAN_REGEX.sub(" ", value)
    value = re.sub(r"\s*,\s*", ", ", value)
    value = re.sub(r"(?:,\s*){2,}", ", ", value)
    value = value.strip(" ,-/&")
    value = MULTISPACE_REGEX.sub(" ", value)
    return value


def normalize_for_matching(text: Optional[str]) -> str:
    """Aggressive token-only normalization removing commas and filler punctuation."""
    norm = normalize_text(text)
    norm = re.sub(r"[,/&\-]+", " ", norm)
    return MULTISPACE_REGEX.sub(" ", norm).strip()


def extract_pincode(text: str) -> Optional[str]:
    """Extract a 6-digit Indian PIN code if present."""
    if not text:
        return None
    match = PINCODE_REGEX.search(text)
    return match.group(1) if match else None


def detect_state(text: str) -> Optional[str]:
    """Detect an Indian state or UT name from normalized text."""
    if not text:
        return None
    padded = f" {normalize_for_matching(text)} "
    # Check longest keys first to prefer "uttar pradesh" over "up"
    for key in sorted(INDIAN_STATES.keys(), key=len, reverse=True):
        if f" {key} " in padded:
            return INDIAN_STATES[key]
    return None


def split_address_segments(text: str) -> List[str]:
    """Split a normalized address string into comma-delimited segments."""
    norm = normalize_text(text)
    if not norm:
        return []
    return [seg.strip() for seg in norm.split(",") if seg.strip()]


def build_context_hash(
    dataset_id: Optional[str] = None,
    state: Optional[str] = None,
    city: Optional[str] = None,
    bounds: Optional[List[float]] = None,
) -> str:
    """Create a deterministic cache key hash for the geographical search context."""
    parts = [
        str(dataset_id or ""),
        normalize_for_matching(state or ""),
        normalize_for_matching(city or ""),
        ",".join(f"{b:.4f}" for b in bounds) if bounds and len(bounds) == 4 else "",
    ]
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def phonetic_key_india(text: str) -> str:
    """Lightweight transliteration-friendly phonetic key for Indian place spelling variants.

    Helps reconcile common pairs like Damas/Dumas, Baroda/Varoda, gaon/gam, etc.
    """
    s = normalize_for_matching(text)
    if not s:
        return ""
    replacements = [
        ("ph", "f"),
        ("bh", "b"),
        ("dh", "d"),
        ("th", "t"),
        ("kh", "k"),
        ("gh", "g"),
        ("sh", "s"),
        ("zh", "z"),
        ("chh", "ch"),
        ("ee", "i"),
        ("oo", "u"),
        ("aa", "a"),
        ("w", "v"),
        ("q", "k"),
        ("z", "j"),
        ("ck", "k"),
        ("c", "k"),
    ]
    for src, dst in replacements:
        s = s.replace(src, dst)
    # Collapse duplicate adjacent characters
    s = re.sub(r"(.)\1+", r"\1", s)
    # Soften unstressed vowel differences for consonant skeleton
    skeleton_tokens: List[str] = []
    for tok in s.split():
        if len(tok) <= 2:
            skeleton_tokens.append(tok)
        else:
            head = tok[0]
            tail = re.sub(r"[aeiou]", "", tok[1:])
            skeleton_tokens.append(head + tail)
    return " ".join(skeleton_tokens)


def strip_country_suffix(text: str) -> Tuple[str, bool]:
    """Remove trailing ', india' suffix if present."""
    norm = normalize_text(text)
    if re.search(r"(?:,\s*|\s+)india$", norm):
        cleaned = re.sub(r"(?:,\s*|\s+)india$", "", norm).strip(" ,")
        return cleaned, True
    return norm, False
