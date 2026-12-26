import gzip
import json
from datetime import date

from agent.collectors import massgis
from agent.db import store
from agent.discovery.screens import screen_property
from agent.scoring import submarket_of


def _row(**kw):
    base = {"PROP_ID": "01_016_0010A", "TOWN_ID": 348, "SITE_ADDR": "5 CHANNING WAY", "CITY": "WORCESTER",
            "ZIP": "01605 2713", "USE_CODE": "1010", "USE_DESC": "Single Family Residential", "FY": 2026,
            "LAND_VAL": 104000, "BLDG_VAL": 264500, "OTHER_VAL": 0, "TOTAL_VAL": 368500, "LS_DATE": "20050430",
            "LS_PRICE": 380000, "LS_BOOK": "71921", "LS_PAGE": "0061", "OWNER1": "DOE,JANE",
            "OWN_ADDR": "PO BOX 9", "OWN_CITY": "BOSTON", "OWN_STATE": "MA", "OWN_ZIP": "02101",
            "YEAR_BUILT": 1890, "RES_AREA": 1836, "UNITS": 0, "STYLE": "Conventional", "NUM_ROOMS": 8}
    base.update(kw)
    return base


def _file(tmp_path, rows):
    p = tmp_path / "m.jsonl.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return p


def test_massgis_ingest_types_sales_and_screens(conn, cfg, tmp_path):
    store.ensure_market(conn, cfg.market("worcester"))
    rows = [
        _row(),
        _row(PROP_ID="02_1", SITE_ADDR="10 ELM ST", USE_CODE="104", TOTAL_VAL=500000, LS_DATE="20261223",
             OWN_ADDR="10 ELM ST", OWN_CITY="WORCESTER"),                      # future sale date rejected
        _row(PROP_ID="03_1", SITE_ADDR="1 MAIN ST UNIT 2", USE_CODE="102", LS_PRICE=1, CITY="SHREWSBURY",
             TOWN_ID=271, ZIP="01545"),                                       # nominal sale
        _row(PROP_ID="04_1", USE_CODE="3400"),
        _row(PROP_ID="05_1", SITE_ADDR="23 LAMPLIGHTER DR", BLDG_VAL=1002700, OTHER_VAL=41700),                                # commercial, skipped
    ]
    st = massgis.ingest(conn, _file(tmp_path, rows), "massgis_parcels", cfg.sources["massgis_parcels"],
                        today=date(2026, 12, 22))
    assert st["properties"] == 4 and st["skipped"] == 1 and st["sales_rejected_dates"] == 1
    by = {r["parcel_id"]: r["property_id"] for r in conn.execute("SELECT parcel_id, property_id FROM properties")}
    f = store.facts(conn, by["348-02_1"])
    assert f["property_type"]["value"] == "multi_unit" and f["units"]["value"] == "2"
    assert f["tenure"]["kind"] == "assumption"
    g = store.facts(conn, by["348-01_016_0010A"])
    assert g["assessed_building"]["value"] == "264500" or float(g["assessed_building"]["value"]) == 264500
    sales = dict(conn.execute("SELECT property_id, arms_length FROM transactions").fetchall())
    assert sales == {by["348-01_016_0010A"]: None, by["271-03_1"]: 0, by["348-05_1"]: None}
    pf = conn.execute("SELECT * FROM property_price_fields WHERE property_id=?", (by["348-01_016_0010A"],)).fetchone()
    assert pf["last_sale_price"] == 380000 and pf["last_sale_arms_length"] == "unknown (validity not coded)"
    assert pf["current_asking_price"] is None and pf["total_assessed_value"] == 368500
    h = store.facts(conn, by["348-05_1"])  # page 'Improvements' = building + extra features
    assert float(h["assessed_building"]["value"]) == 1044400
    assert float(h["assessed_building_main"]["value"]) == 1002700 and float(h["assessed_other"]["value"]) == 41700
    market = cfg.market("worcester")
    r = screen_property(conn, by["348-01_016_0010A"], market, today=date(2026, 12, 22))
    assert r.passed and r.range_status == "assessed_in_range"
    assert "absentee_owner" in r.signal_keys and "long_ownership" in r.signal_keys
    r2 = screen_property(conn, by["348-02_1"], market, today=date(2026, 12, 22))
    assert "absentee_owner" not in r2.signal_keys  # owner mails to the property
    rules = market["submarkets"]
    assert submarket_of(store.facts(conn, by["348-01_016_0010A"]), rules) == "Worcester 01605"
    assert submarket_of(store.facts(conn, by["271-03_1"]), rules) == "Shrewsbury"
    again = massgis.ingest(conn, _file(tmp_path, rows), "massgis_parcels", cfg.sources["massgis_parcels"])
    assert again.get("already_loaded") == 1
