import json
from datetime import date

import pytest

from agent.collectors import holis
from agent.config import KillSwitchEngaged
from agent.db import store
from agent.decisions import import_from_workbook, latest, record
from agent.demo import write_demo_files
from agent.discovery.screens import run_screens, screen_property
from agent.imports import manual
from agent.reporting.build import build


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


ASSESS = """TMK,CLASS,LANDVALUE,BLDGVALUE,SITEADDRESS,TENURE,YRBLT,LIVAREA
1-2-3-004:005,Residential,600000,100000,10 Test St,FEE,1960,1200
230040060000,Residential,500000,400000,12 Test St,LEASEHOLD,1990,1500
230040070012,Residential,300000,200000,14 Test St #12,,2001,800
230040080000,Commercial,900000,300000,16 Test St,FEE,1975,5000
bad-tmk,Residential,1,1,x,FEE,1,1
"""
OWNERS = """TMK,OWNER,OWNTYPE,MAILADDR
230040050000,SMITH JOHN,Fee Owner,PO Box 1 Las Vegas NV
230040060000,DOE JANE,Fee Owner,12 Test St
230040070012,ROE R,Fee Owner,14 Test St #12
"""


@pytest.fixture
def loaded(conn, cfg, tmp_path):
    a = _write(tmp_path / "a.csv", ASSESS)
    o = _write(tmp_path / "o.csv", OWNERS)
    st = holis.ingest_assessment(conn, a, "holis_assessment", cfg.sources["holis_assessment"])
    holis.ingest_owners(conn, o, "holis_owners", cfg.sources["holis_owners"])
    return conn, st, a


def test_ingest_counts_and_rejects(loaded):
    conn, st, _ = loaded
    assert st.properties_touched == 4
    assert len(st.rejected) == 1 and st.rejected[0][0] == 6


def test_ingest_idempotent(loaded, cfg):
    conn, _, path = loaded
    before = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    again = holis.ingest_assessment(conn, path, "holis_assessment", cfg.sources["holis_assessment"])
    assert again.already_loaded
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == before


def test_changed_value_supersedes(loaded, cfg, tmp_path):
    conn, _, _ = loaded
    changed = _write(tmp_path / "a2.csv", ASSESS.replace("600000,100000", "650000,100000"))
    holis.ingest_assessment(conn, changed, "holis_assessment", cfg.sources["holis_assessment"])
    pid = conn.execute("SELECT property_id FROM properties WHERE parcel_id='230040050000'").fetchone()[0]
    hist = conn.execute("SELECT value, superseded FROM observations WHERE property_id=? AND field='assessed_land' "
                        "ORDER BY observation_id", (pid,)).fetchall()
    assert [tuple(r) for r in hist] == [("600000.0", 1), ("650000.0", 0)]


def test_missing_column_fails_loudly(conn, cfg, tmp_path):
    bad = _write(tmp_path / "bad.csv", "PARCEL,VALUE\n1,2\n")
    with pytest.raises(holis.SchemaMismatch):
        holis.ingest_assessment(conn, bad, "holis_assessment", cfg.sources["holis_assessment"])


def test_classification_and_unknown_tenure(loaded):
    conn, _, _ = loaded
    pid = conn.execute("SELECT property_id FROM properties WHERE parcel_id='230040070012'").fetchone()[0]
    f = store.facts(conn, pid)
    assert f["property_type"]["value"] == "condo"
    assert f["tenure"]["value"] is None and f["tenure"]["kind"] == "unknown"


def test_unapproved_source_blocked(cfg):
    cfg.sources["oahu_tmk_parcels"]["approved"] = False
    with pytest.raises(PermissionError):
        cfg.require_approved("oahu_tmk_parcels")
    with pytest.raises(KeyError):
        cfg.require_approved("no_such_source")


def test_kill_switch(cfg, project):
    cfg.check_kill_switch()
    (project / "STOP").write_text("")
    with pytest.raises(KillSwitchEngaged):
        cfg.check_kill_switch()


def test_sales_import_and_arms_length(loaded, tmp_path):
    conn, _, _ = loaded
    f = _write(tmp_path / "s.csv", "tmk,sale_date,price,deed_ref\n"
               "1-2-3-004:005,2005-01-02,500000,D1\n"
               "1-2-3-004:005,2008-01-02,10,D2\n"
               "230040060000,2010-05-05,100000,D3\n"
               "999999990000,2010-05-05,100000,D4\n"
               "230040060000,2999-01-01,1,D5\n")
    st = manual.import_sales(conn, f)
    assert st.imported == 3 and len(st.unmatched) == 1 and len(st.invalid) == 1
    flags = dict(conn.execute("SELECT deed_ref, arms_length FROM transactions").fetchall())
    assert flags == {"D1": 1, "D2": 0, "D3": 0}
    assert manual.import_sales(conn, f).imported == 0  # rerun adds nothing


def test_listing_import_by_address(loaded, tmp_path):
    conn, _, _ = loaded
    f = _write(tmp_path / "l.csv", "tmk,address,price,days_on_market\n"
               ",10 Test Street,799000,45\n,99 Nowhere Rd,1,1\n,10 Test St,-5,1\n")
    st = manual.import_listings(conn, f)
    assert st.imported == 1 and len(st.unmatched) == 1 and len(st.invalid) == 1


def test_screens(loaded, cfg, tmp_path):
    conn, _, _ = loaded
    market = cfg.market("oahu")
    manual.import_sales(conn, _write(tmp_path / "s.csv", "tmk,sale_date,price\n230040050000,2000-01-01,400000\n"))
    by = {r["parcel_id"]: r["property_id"] for r in conn.execute("SELECT parcel_id, property_id FROM properties")}
    r1 = screen_property(conn, by["230040050000"], market, today=date(2026, 12, 20))
    assert r1.passed
    assert any("absentee" in s for s in r1.signals)
    assert any("owned about 27 years" in s for s in r1.signals)
    assert any("14%" in s for s in r1.signals)
    r2 = screen_property(conn, by["230040060000"], market)
    assert r2.passed and r2.category == "leasehold_research"  # separate list, not the shortlist
    assert r1.category == "shortlist" and r1.price is None and r1.range_status == "assessed_in_range"
    r3 = screen_property(conn, by["230040070012"], market)
    assert r3.passed and "land tenure (fee simple or leasehold)" in r3.missing
    r4 = screen_property(conn, by["230040080000"], market)
    assert not r4.passed and any("non_residential" in f for f in r4.failed)


def test_report_and_decision_roundtrip(conn, cfg, tmp_path):
    files = write_demo_files(tmp_path / "demo", n=30)
    src = cfg.sources["demo"]
    holis.ingest_assessment(conn, files["assessment"], "demo",
                            {**src, "field_map": cfg.sources["holis_assessment"]["field_map"]}, is_demo=True)
    holis.ingest_owners(conn, files["owners"], "demo",
                        {**src, "field_map": cfg.sources["holis_owners"]["field_map"]}, is_demo=True)
    job = store.start_job(conn, "screen")
    run_screens(conn, job, cfg.market("oahu"))
    store.finish_job(conn, job, "succeeded")
    paths = build(conn, tmp_path / "reports", "Oahu")
    md = paths.md.read_text()
    assert "DEMO DATA PRESENT" in md and "Properties screened:** 30" in md
    assert "Investment score" in md

    import openpyxl
    wb = openpyxl.load_workbook(paths.xlsx)
    assert wb.sheetnames == ["Dashboard", "Candidates", "Outside price range", "Leasehold research", "Submarkets",
                             "Property database", "Sales, last 24 months", "Source log"]
    ws = wb["Candidates"]
    headers = [c.value for c in ws[1]]
    pid = ws.cell(2, headers.index("Property ID") + 1).value
    ws.cell(2, headers.index("Decision") + 1).value = "investigate"
    ws.cell(2, headers.index("Decision reason") + 1).value = "check roof"
    wb.save(paths.xlsx)
    n, problems = import_from_workbook(conn, paths.xlsx)
    assert n == 1 and not problems
    assert latest(conn, "property", pid)["decision"] == "investigate"
    assert import_from_workbook(conn, paths.xlsx)[0] == 0  # importing twice changes nothing


def test_decision_validation(conn):
    with pytest.raises(ValueError):
        record(conn, "property", "1", "buy it now")


def test_quality_and_verification(loaded, cfg, tmp_path):
    from agent import quality as q
    conn, _, _ = loaded
    job = store.start_job(conn, "screen")
    run_screens(conn, job, cfg.market("oahu"))
    store.finish_job(conn, job, "succeeded")
    text, stats = q.quality_report(conn)
    assert stats["total"] == 4 and "Coverage" in text
    path = q.write_sample(conn, tmp_path / "v.csv", n=5, seed=1)
    df = __import__("pandas").read_csv(path, dtype=str, keep_default_na=False)
    assert len(df) == 2 and df["official_page"].str.contains("KeyValue=2300400").all()
    df.loc[0, "owner_matches (Y/N)"] = "Y"
    df.loc[1, "owner_matches (Y/N)"] = "n"
    df.loc[0, "address_matches (Y/N)"] = "maybe"
    df.to_csv(path, index=False)
    n, rates = q.import_verification(conn, path)
    assert n == 2 and rates["owner"] == (1, 2)


def test_price_ranges_by_type_and_outside_range(loaded, cfg, tmp_path):
    conn, _, _ = loaded
    market = cfg.market("oahu")
    by = {r["parcel_id"]: r["property_id"] for r in conn.execute("SELECT parcel_id, property_id FROM properties")}
    pid = by["230040050000"]  # single family, assessed $700,000, absentee
    # asking price from a listing takes precedence over the assessed value
    manual.import_listings(conn, _write(tmp_path / "l.csv", "tmk,price\n230040050000,1250000\n"))
    r = screen_property(conn, pid, market)
    assert r.price == 1250000 and r.price_basis == "asking (listing)"
    # $1.25M is above the $1.1M single-family range but within 25%: needs 2 signals to be flagged
    assert r.category == "outside_range" if len(r.signals) >= 2 else r.category == "rejected"
    market["screens"]["outside_range"]["min_signals"] = 0
    r = screen_property(conn, pid, market)
    assert r.passed and r.category == "outside_range" and any("above single_family range" in x for x in r.notes)
    manual.import_listings(conn, _write(tmp_path / "l2.csv", "tmk,price\n230040050000,2000000\n"))
    r = screen_property(conn, pid, market)
    assert not r.passed and any("above single_family range" in x for x in r.failed)


def test_leasehold_can_join_shortlist_when_approved(loaded, cfg):
    conn, _, _ = loaded
    market = cfg.market("oahu")
    market["screens"]["leasehold"]["include_in_shortlist"] = True
    pid = conn.execute("SELECT property_id FROM properties WHERE parcel_id='230040060000'").fetchone()[0]
    assert screen_property(conn, pid, market).category == "shortlist"


def test_worcester_criteria_load(cfg):
    w = cfg.market("worcester")["screens"]["property_types"]
    assert (w["single_family"]["price_min"], w["single_family"]["price_max"]) == (150000, 450000)
    assert w["multi_unit"]["units_max"] == 4 and w["condo"]["price_max"] == 300000


def test_assessed_outside_range_never_excludes_without_asking_price(loaded, cfg):
    conn, _, _ = loaded
    market = cfg.market("oahu")
    market["screens"]["property_types"]["single_family"].update(price_min=1_000_000, price_max=2_000_000)
    pid = conn.execute("SELECT property_id FROM properties WHERE parcel_id='230040050000'").fetchone()[0]
    r = screen_property(conn, pid, market)  # assessed $700,000, no listing
    assert r.passed and r.category == "shortlist" and r.range_status == "assessed_outside_range"
    assert r.price is None and "current asking price" in r.missing
    assert any("preliminary indicator only" in n for n in r.notes)
