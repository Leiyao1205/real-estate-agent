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
from ..normalize.address import address_key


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
        site = row["address"] if row else None
        if mail is None or site is None:
            res.missing.append("owner mailing or site address")
        else:
            mk, sk = address_key(mail) or "", address_key(site) or ""
            if mk != sk and not mk.startswith(sk):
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
