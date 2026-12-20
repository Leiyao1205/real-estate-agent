"""Deterministic Phase 2 screens.

Hard rules exclude a property and say why. Signals are observable facts that
move a property up the review order; their count is a preliminary sort key,
not a score or a probability. Missing data never passes silently: it is
listed under 'missing' so you can see what to look up.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ..db import store
from ..normalize.address import address_key, match_score


@dataclass
class ScreenResult:
    property_id: int
    passed: bool
    failed: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def _f(facts: dict, name: str) -> Any:
    row = facts.get(name)
    return None if row is None else row["value"]


def _num(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except ValueError:
        return None


def _street(key: str) -> str:
    """Street part of a normalized address: drop the house number and anything from '#' on."""
    parts = key.split(" # ", 1)[0].split(" ")
    return " ".join(parts[1:] if parts and any(ch.isdigit() for ch in parts[0]) else parts).replace(" ", "")


def is_absentee(mail: str, sites: list[str], multi: bool = False) -> bool:
    """True only when the mailing address matches none of the parcel's site addresses.
    For condo and multi-unit parcels, a mailing address on the same street counts as
    on-site, because large complexes have several building numbers."""
    mk = address_key(mail) or ""
    for site in sites:
        sk = address_key(site) or ""
        if not sk:
            continue
        base = mk.split(" # ", 1)[0]
        if mk == sk or mk.startswith(sk + " ") or match_score(mail, site) >= 92 or match_score(base, sk) >= 92:
            return False
        if mk.split(" # ", 1)[0] == sk.split(" # ", 1)[0]:
            return False
        if multi and _street(mk) and _street(mk) == _street(sk):
            return False
    return True


def last_arms_length_sale(conn: sqlite3.Connection, property_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM transactions WHERE property_id=? AND (arms_length IS NULL OR arms_length=1) "
        "ORDER BY sale_date DESC LIMIT 1", (property_id,)).fetchone()


def screen_property(conn: sqlite3.Connection, property_id: int, cfg: dict[str, Any],
                    today: date | None = None) -> ScreenResult:
    today = today or date.today()
    s = cfg["screens"]
    facts = store.facts(conn, property_id)
    res = ScreenResult(property_id, passed=True)

    ptype = _f(facts, "property_type")
    if ptype is None or ptype == "unknown":
        res.missing.append("property type")
    elif ptype not in s["property_classes"]:
        res.failed.append(f"property type {ptype} not in {s['property_classes']}")

    ten = _f(facts, "tenure")
    if ten is None:
        res.missing.append("land tenure (fee simple or leasehold)")
    elif ten not in s["tenure_allowed"]:
        res.failed.append(f"tenure {ten} not allowed")

    owners_raw = _f(facts, "owner_names")
    owners = json.loads(owners_raw) if owners_raw and owners_raw.startswith("[") else ([owners_raw] if owners_raw else [])
    for pat in s.get("excluded_owner_patterns", []):
        if any(o.strip().upper() == pat or o.strip().upper().startswith(pat + " ") or
               (len(pat) > 3 and pat in o.upper()) for o in owners):
            res.failed.append(f"owner is {pat} (not an open-market property)")
            break

    total = _num(_f(facts, "assessed_total"))
    if total is None:
        res.missing.append("assessed value")
    else:
        if total < s["assessed_total_min"]:
            res.failed.append(f"assessed ${total:,.0f} below ${s['assessed_total_min']:,.0f}")
        if total > s["assessed_total_max"]:
            res.failed.append(f"assessed ${total:,.0f} above ${s['assessed_total_max']:,.0f}")

    sig = s.get("signals", {})
    if sig.get("absentee_owner"):
        mail = _f(facts, "owner_mailing_address")
        row = conn.execute("SELECT address FROM properties WHERE property_id=?", (property_id,)).fetchone()
        sites = [a for a in (_f(facts, "site_addresses") or "").split(" | ") if a]
        if _f(facts, "project_address") and not sites:
            sites = [_f(facts, "project_address")]
        if row and row["address"] and row["address"] not in sites:
            sites.append(row["address"])
        if mail is None or not sites:
            res.missing.append("owner mailing or site address")
        elif is_absentee(mail, sites, multi=_f(facts, "property_type") in ("condo", "multi_unit")):
            res.signals.append("absentee owner (mailing address differs from property)")

    years = sig.get("long_ownership_years")
    if years:
        sale = last_arms_length_sale(conn, property_id)
        if sale is None:
            res.missing.append("last sale date")
        else:
            held = (today - date.fromisoformat(sale["sale_date"])).days / 365.25
            if held >= years:
                res.signals.append(f"owned about {held:.0f} years (last sale {sale['sale_date']})")

    ratio_max = sig.get("building_to_total_ratio_max")
    bldg = _num(_f(facts, "assessed_building"))
    if ratio_max and total and bldg is not None and total > 0:
        if bldg / total <= ratio_max:
            res.signals.append(f"building is {bldg / total:.0%} of assessed value (possible dated improvements)")

    lst = conn.execute("SELECT * FROM listings WHERE property_id=? ORDER BY observed_at DESC LIMIT 1",
                       (property_id,)).fetchone()
    if lst is not None:
        res.signals.append(f"listed at ${lst['price']:,.0f}" + (f", {lst['days_on_market']} days on market" if lst["days_on_market"] is not None else ""))

    res.passed = not res.failed
    return res


def run_screens(conn: sqlite3.Connection, job_id: int, cfg: dict[str, Any], market_id: str = "oahu") -> list[ScreenResult]:
    results = []
    ids = [r["property_id"] for r in conn.execute("SELECT property_id FROM properties WHERE market_id=?", (market_id,))]
    with conn:
        for pid in ids:
            r = screen_property(conn, pid, cfg)
            results.append(r)
            conn.execute(
                "INSERT INTO screen_results (run_id, property_id, passed, failed_rules, signals, missing, signal_count, config_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, pid, int(r.passed), json.dumps(r.failed), json.dumps(r.signals), json.dumps(r.missing),
                 len(r.signals), cfg.get("_hash")),
            )
    return results
