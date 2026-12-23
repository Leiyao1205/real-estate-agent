"""Two separate scores.

Research priority (0-100) ranks which properties deserve more research now, from evidence
already collected. It is not a measure of profit.

Investment opportunity (0-100) measures financial attractiveness. It is computed only when every
required input exists with enough confidence; otherwise it stays None and lists what is missing.
Missing information never adds points to either score.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from .db import store

CONF_RANK = {"low": 0, "medium": 1, "high": 2}


def _v(facts: dict[str, Any], name: str) -> Any:
    row = facts.get(name)
    return None if row is None else row["value"]


@dataclass
class Scores:
    research_priority: float
    research_components: dict[str, Any]
    investment_score: float | None
    investment_missing: list[str] = field(default_factory=list)


def submarket_of(facts_or_region: dict[str, Any] | tuple[str | None, str | None], rules: list[dict[str, Any]]) -> str:
    """Apply the market's ordered submarket rules to a parcel's realtor region and neighborhood."""
    if isinstance(facts_or_region, tuple):
        region, hood = facts_or_region
    else:
        region, hood = _v(facts_or_region, "region"), _v(facts_or_region, "neighborhood")
    region, hood = (region or "").strip(), (hood or "").strip()
    if not region:
        return "Unassigned (no address point)"
    for rule in rules or []:
        if rule.get("region") and rule["region"] != region:
            continue
        if rule.get("neighborhoods") and hood not in rule["neighborhoods"]:
            continue
        if rule.get("neighborhood_prefix") and not any(hood.startswith(p) for p in rule["neighborhood_prefix"]):
            continue
        if rule.get("name_template"):
            return rule["name_template"].format(region=region, region_title=region.title(),
                                                neighborhood=hood or "(ZIP not recorded)")
        return rule["name"]
    return f"Other: {region}"


def research_priority(screen: dict[str, Any], facts: dict[str, Any], cfg: dict[str, Any],
                      submarket: str | None = None) -> tuple[float, dict[str, Any]]:
    rp = cfg["research_priority"]
    comp: dict[str, Any] = {}
    prio = screen.get("priority")
    if prio is not None:
        comp["property type priority"] = rp["type_priority"].get(int(prio), rp["type_priority"].get(str(prio), 0))
    for key in json.loads(screen.get("signal_keys") or "[]"):
        pts = rp["signals"].get(key, 0)
        if pts:
            comp[key.replace("_", " ")] = pts
    status = screen.get("range_status")
    if status:
        comp[f"price: {status.replace('_', ' ')}"] = rp["price_indicator"].get(status, 0)
    known = 0
    checks = [
        _v(facts, "address_source") in ("city_location_address", "address_points"),
        _v(facts, "owner_mailing_address") is not None,
        _v(facts, "tenure") is not None,
        _v(facts, "property_type") not in (None, "unknown"),
    ]
    known = sum(bool(c) for c in checks)
    comp["data reliability"] = round(rp.get("data_reliability_max", 0) * known / len(checks), 1)
    if submarket and rp.get("submarket_attention", {}).get(submarket):
        comp[f"submarket {submarket}"] = rp["submarket_attention"][submarket]
    total = min(100.0, float(sum(v for v in comp.values() if isinstance(v, (int, float)))))
    return total, comp


def _interp(x: float, table: list[list[float]]) -> float:
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def investment_opportunity(conn: sqlite3.Connection, property_id: int, cfg: dict[str, Any],
                           deal: dict[str, Any], buyers_matching: int | None = None,
                           comps_count: int | None = None, data_reliability: float | None = None
                           ) -> tuple[float | None, list[str]]:
    io = cfg["investment_opportunity"]
    req = io["required_inputs"]
    missing: list[str] = []
    vals = {r["value_type"]: r for r in conn.execute(
        "SELECT value_type, amount, kind, confidence FROM valuations WHERE property_id=? AND superseded=0",
        (property_id,))}
    pf = conn.execute("SELECT * FROM property_price_fields WHERE property_id=?", (property_id,)).fetchone()

    purchase = None
    if pf and pf["maximum_allowable_offer"] and vals["maximum_allowable_offer"]["kind"] in ("verified", "calculated"):
        purchase = pf["maximum_allowable_offer"]
    elif pf and pf["current_asking_price"]:
        purchase = pf["current_asking_price"]
    if purchase is None:
        missing.append("purchase basis (current asking price or maximum allowable offer)")

    def reliable(vtype: str) -> float | None:
        v = vals.get(vtype)
        need = CONF_RANK[req[vtype]["min_confidence"]]
        if v is None:
            missing.append(vtype.replace("_", " "))
            return None
        if CONF_RANK.get(v["confidence"] or "low", 0) < need:
            missing.append(f"{vtype.replace('_', ' ')} with {req[vtype]['min_confidence']} or better confidence")
            return None
        return v["amount"]

    arv = reliable("after_repair_value")
    rehab = reliable("renovation_cost_estimate")
    if comps_count is None or comps_count < req["comparable_sales_count"]["min"]:
        missing.append(f"at least {req['comparable_sales_count']['min']} comparable sales")
    if buyers_matching is None or buyers_matching < req["verified_buyer_demand"]["min_matching_buyers"]:
        missing.append("verified buyer demand")
    if missing:
        return None, missing

    c = io["costs"]
    fee = deal["assignment_fee"]["target"]
    buyer_cost = (purchase + fee) * (1 + c["buyer_closing_pct"])
    holding = (purchase + fee) * c["holding_cost_pct_per_month"] * c["holding_months"]
    net_sale = arv * (1 - c["selling_cost_pct"])
    margin = (net_sale - buyer_cost - rehab - holding) / arv
    w = io["weights"]
    parts = {
        "margin": _interp(margin, io["margin_to_points"]),
        "liquidity": min(100.0, comps_count * 10.0),
        "buyer_demand": min(100.0, buyers_matching * 25.0),
        "data_reliability": data_reliability if data_reliability is not None else 0.0,
    }
    return round(sum(parts[k] * w[k] for k in w), 1), []


def run_scores(conn: sqlite3.Connection, screen_run: int, job_id: int, scoring_cfg: dict[str, Any],
               market_cfg: dict[str, Any], deal_cfg: dict[str, Any]) -> int:
    rows = conn.execute("SELECT * FROM screen_results WHERE run_id=? AND passed=1", (screen_run,)).fetchall()
    rules = market_cfg.get("submarkets") if isinstance(market_cfg.get("submarkets"), list) else []
    n = 0
    with conn:
        for r in rows:
            facts = store.facts(conn, r["property_id"])
            sub = submarket_of(facts, rules)
            rp, comp = research_priority(dict(r), facts, scoring_cfg, sub)
            dr = comp.get("data reliability", 0) / max(scoring_cfg["research_priority"].get("data_reliability_max", 1), 1) * 100
            inv, missing = investment_opportunity(conn, r["property_id"], scoring_cfg, deal_cfg,
                                                  data_reliability=dr)
            conn.execute("INSERT INTO scores (run_id, property_id, research_priority, research_components, "
                         "investment_score, investment_missing, config_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (job_id, r["property_id"], rp, json.dumps(comp), inv, json.dumps(missing),
                          scoring_cfg.get("_hash")))
            n += 1
    return n
