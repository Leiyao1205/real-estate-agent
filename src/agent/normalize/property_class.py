"""Map raw assessor or zoning classes to the agent's property types.

Honolulu's assessment table has no usable class field, so the raw class is
the parcel's zoning (from SEPARATIONS), e.g. '006 - R-5 Residential'. A
non-zero CPR number on the TMK marks a condominium or CPR unit. Unmapped
values become 'unknown', never a guess.
"""
from __future__ import annotations

from .tmk import TMK

_RESIDENTIAL = {"residential", "residential a", "homeowner", "res", "residential-a"}
_MULTI = {"apartment", "multi-family", "multifamily", "multi unit", "multi-unit"}
_NON_RES = {"commercial", "industrial", "agricultural", "preservation", "hotel and resort",
            "hotel/resort", "public service", "vacant agricultural", "conservation"}
_NON_RES_WORDS = ("business", "industrial", "agricultur", " ag-", "preservation", "resort", "military",
                  "public precinct", "state jurisdiction", "waterfront")


def classify(raw_class: str | None, tmk: TMK, units: int | None = None) -> str:
    cls = str(raw_class or "").strip().lower()
    padded = f" {cls}"
    if cls in _NON_RES or any(w in padded for w in _NON_RES_WORDS):
        return "non_residential"
    if tmk.is_condo_unit:
        return "condo"
    if cls in _MULTI or "apartment" in cls or (units is not None and units >= 2):
        return "multi_unit"
    if cls in _RESIDENTIAL or "residential" in cls or "country" in cls:
        return "single_family"
    return "unknown"


def tenure(raw: str | None) -> str:
    t = str(raw or "").strip().lower()
    if t in {"fee", "fee simple", "fs", "f"}:
        return "fee_simple"
    if t in {"leasehold", "lease", "lh", "l"}:
        return "leasehold"
    return "unknown"
