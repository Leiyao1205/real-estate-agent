import json

import pytest

from agent import valuations
from agent.scoring import investment_opportunity, research_priority, submarket_of


def _pid(conn):
    from agent.db import store
    return store.upsert_property(conn, "oahu", "123456780000", "x", "x")


def test_price_fields_stay_separate(conn):
    pid = _pid(conn)
    valuations.record(conn, pid, "after_repair_value", 900000, "estimate", "comps v1", "2026-12-23", confidence="medium")
    pf = valuations.price_fields(conn, pid)
    assert pf["estimated_arv"] == 900000
    for other in ("current_asking_price", "estimated_as_is_value", "maximum_allowable_offer",
                  "negotiated_purchase_price", "last_sale_price", "total_assessed_value"):
        assert pf[other] is None
    with pytest.raises(ValueError):
        valuations.record(conn, pid, "asking_price", 1, "estimate", "x", "2026-12-23")
    with pytest.raises(ValueError):
        valuations.record(conn, pid, "after_repair_value", 1, "estimate", " ", "2026-12-23")
    with pytest.raises(ValueError):  # a negotiated price must be from a signed agreement
        valuations.record(conn, pid, "negotiated_purchase_price", 500000, "estimate", "guess", "2026-12-23")
    valuations.record(conn, pid, "after_repair_value", 880000, "estimate", "comps v2", "2026-12-24", confidence="medium")
    assert valuations.price_fields(conn, pid)["estimated_arv"] == 880000  # old one superseded, not summed


def test_investment_score_blank_until_evidence(conn, cfg):
    pid = _pid(conn)
    sc, deal = cfg.scoring(), cfg.deal()
    score, missing = investment_opportunity(conn, pid, sc, deal)
    assert score is None and len(missing) == 5
    valuations.record(conn, pid, "after_repair_value", 900000, "estimate", "comps", "2026-12-23", confidence="low")
    valuations.record(conn, pid, "renovation_cost_estimate", 60000, "estimate", "walkthrough", "2026-12-23",
                      confidence="medium")
    conn.execute("INSERT INTO listings (property_id, price, observed_at) VALUES (?, 600000, '2026-12-23')", (pid,))
    score, missing = investment_opportunity(conn, pid, sc, deal, buyers_matching=2, comps_count=5)
    assert score is None and missing == ["after repair value with medium or better confidence"]
    valuations.record(conn, pid, "after_repair_value", 900000, "estimate", "comps", "2026-12-23", confidence="medium")
    score, missing = investment_opportunity(conn, pid, sc, deal, buyers_matching=2, comps_count=5, data_reliability=100)
    assert missing == [] and 0 < score <= 100


def test_missing_data_never_raises_research_priority(cfg):
    sc = cfg.scoring()
    base = {"priority": 1, "signal_keys": json.dumps(["absentee_owner"]), "range_status": "assessed_in_range"}
    full = {"address_source": {"value": "city_location_address"}, "owner_mailing_address": {"value": "x"},
            "tenure": {"value": "fee_simple"}, "property_type": {"value": "single_family"}}
    hi, _ = research_priority(base, full, sc)
    lo, comp = research_priority(base, {}, sc)
    assert hi > lo and comp["data reliability"] == 0
    unknown_price, _ = research_priority({**base, "range_status": None}, full, sc)
    assert unknown_price < hi


def test_submarket_rules(cfg):
    rules = cfg.market("oahu")["submarkets"]
    assert submarket_of(("Leeward", "Makaha"), rules) == "Makaha"
    assert submarket_of(("Leeward", "Keola O Pokai Bay"), rules) == "Waianae"
    assert submarket_of(("Pearl City", "Aiea Heights"), rules) == "Aiea"
    assert submarket_of(("Pearl City", "Pearlridge"), rules) == "Pearl City"
    assert submarket_of(("Makakilo", "Makakilo-Highlands"), rules) == "Kapolei"
    assert submarket_of(("Metro", "Kalihi Valley"), rules) == "Kalihi"
    assert submarket_of(("Metro", "Manoa Area"), rules) == "Other: Metro"
    assert submarket_of((None, None), rules).startswith("Unassigned")
