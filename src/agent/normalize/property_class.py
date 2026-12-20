"""Map raw assessor classes to the agent's property types.

Honolulu's tax classes (e.g. 'Residential', 'Residential A') do not say
whether a property is a house or condo, so a non-zero CPR number on the TMK
is used to mark condo units. Unmapped values become 'unknown', never a guess.
"""
from __future__ import annotations

from .tmk import TMK

_RESIDENTIAL = {"residential", "residential a", "homeowner", "res", "residential-a"}
_MULTI = {"apartment", "multi-family", "multifamily", "multi unit", "multi-unit"}
_NON_RES = {"commercial", "industrial", "agricultural", "preservation", "hotel and resort",
            "hotel/resort", "public service", "vacant agricultural", "conservation"}


def classify(raw_class: str | None, tmk: TMK, units: int | None = None) -> str:
    cls = str(raw_class or "").strip().lower()
    if cls in _NON_RES:
        return "non_residential"
    if tmk.is_condo_unit:
        return "condo"
    if cls in _MULTI or (units is not None and units >= 2):
        return "multi_unit"
    if cls in _RESIDENTIAL:
        return "single_family"
    return "unknown"


def tenure(raw: str | None) -> str:
    t = str(raw or "").strip().lower()
    if t in {"fee", "fee simple", "fs", "f"}:
        return "fee_simple"
    if t in {"leasehold", "lease", "lh", "l"}:
        return "leasehold"
    return "unknown"
