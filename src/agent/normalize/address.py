"""Address normalization for matching. Hawaii street names keep their
diacritics stripped (okina and kahako) so 'Kalākaua' and 'Kalakaua' match."""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

_SUFFIX = {
    "street": "st", "st.": "st", "avenue": "ave", "av": "ave", "ave.": "ave",
    "road": "rd", "drive": "dr", "place": "pl", "lane": "ln", "boulevard": "blvd",
    "highway": "hwy", "loop": "lp", "way": "way", "court": "ct", "circle": "cir",
    "parkway": "pkwy", "terrace": "ter", "unit": "#", "apt": "#", "apartment": "#",
    "suite": "#", "ste": "#",
}


def _strip_marks(text: str) -> str:
    text = text.replace("\u02bb", "").replace("\u2018", "").replace("'", "").replace("`", "")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def address_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = _strip_marks(str(raw)).lower().strip()
    if not text:
        return None
    text = re.sub(r"[,]", " ", text)
    text = re.sub(r"#\s*", " # ", text)
    tokens = [t for t in re.split(r"\s+", text) if t]
    tokens = [_SUFFIX.get(t, t) for t in tokens]
    # Hawaii house numbers: '47-0490b' and '47-490b' are the same address
    if tokens and re.fullmatch(r"\d+-\d+[a-z]?", tokens[0]):
        left, right = tokens[0].split("-", 1)
        tokens[0] = f"{left}-{right.lstrip('0') or '0'}"
    # Drop trailing city/state/zip noise commonly appended to site addresses
    stop = {"honolulu", "hi", "hawaii", "kapolei", "ewa", "beach", "waipahu", "kailua", "kaneohe",
            "aiea", "pearl", "city", "mililani", "wahiawa", "waianae", "haleiwa", "waimanalo"}
    while tokens and (tokens[-1] in stop or re.fullmatch(r"\d{5}(-\d{4})?", tokens[-1])):
        tokens.pop()
    return " ".join(tokens) or None


def match_score(a: str | None, b: str | None) -> float:
    ka, kb = address_key(a), address_key(b)
    if not ka or not kb:
        return 0.0
    # House numbers must agree exactly; fuzzy match only the rest.
    na, nb = ka.split(" ", 1)[0], kb.split(" ", 1)[0]
    # Hawaii house numbers are often hyphenated (98-1234), so compare the whole token.
    if any(ch.isdigit() for ch in na) and any(ch.isdigit() for ch in nb) and na != nb:
        return 0.0
    return float(fuzz.token_sort_ratio(ka, kb))
