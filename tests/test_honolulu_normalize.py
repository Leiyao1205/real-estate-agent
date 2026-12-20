"""Accuracy rules found by checking parcels against the City's official parcel pages."""
import csv
import gzip
import json
from datetime import date

from agent.collectors import holis
from agent.collectors.honolulu import build_normalized
from agent.db import store
from agent.discovery.screens import screen_property


def _gz(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return path


def _raw(tmp_path):
    return {
        "separations": _gz(tmp_path / "sep.jsonl.gz", [{"tmk": "95086004", "zone": "R-5 Residential", "sepnum": "000"},
                                                        {"tmk": "17039024", "zone": "R-5 Residential", "sepnum": "000"},
                                                        {"tmk": "87033014", "zone": "Country", "sepnum": "000"}]),
        "ownertype": _gz(tmp_path / "ot.jsonl.gz", [
            {"parid": "170390240000", "owntype_desc": "Fee Owner", "taxbillown1": "LEE ANN"},
            {"parid": "170390240000", "owntype_desc": "Fee Owner", "taxbillown1": "LEE BOB"},
            {"parid": "950860040003", "owntype_desc": "Fee Owner", "taxbillown1": "KAI MAE"},
            {"parid": "870330140000", "owntype_desc": "Fee Owner", "taxbillown1": "HAWAIIAN HOME LANDS"}]),
        "addresspoints": _gz(tmp_path / "ap.jsonl.gz", [
            {"tmk": "95086004", "full_number": "95-0231", "streetname": "MAHELU PL", "address_id": 1},
            {"tmk": "95086004", "full_number": "95-0208", "streetname": "MAHELU PL", "address_id": 2},
            {"tmk": "17039024", "full_number": "1234", "streetname": "TEST ST", "address_id": 3},
            {"tmk": "87033014", "full_number": "87-0001", "streetname": "HOME RD", "address_id": 4}]),
        "owndat": _gz(tmp_path / "od.jsonl.gz", [
            {"parid": "170390240000", "taxbillowner": "LEE ANN", "taxbilladdress": "1234 TEST ST",
             "taxbillcity": "HONOLULU", "taxbillstate": "HI", "taxbillzip5": "96817"},
            {"parid": "950860040003", "taxbillowner": "KAI MAE", "taxbilladdress": "PO BOX 9",
             "taxbillcity": "LAS VEGAS", "taxbillstate": "NV", "taxbillzip5": "89101"},
            {"parid": "870330140000", "taxbillowner": "HAWAIIAN HOME LANDS", "addrstreet": "CONDO MASTER"}]),
        "asmtgis": _gz(tmp_path / "as.jsonl.gz", [
            {"parid": "170390240000", "landvalue": 868500, "buildingvalue": 317700, "taxyr": 2026},
            {"parid": "950860040003", "landvalue": 400000, "buildingvalue": 300000, "taxyr": 2026},
            {"parid": "870330140000", "landvalue": 500000, "buildingvalue": 200000, "taxyr": 2026}]),
    }


def _rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["TMK"]: r for r in csv.DictReader(fh)}


def test_cpr_unit_gets_project_not_site_address(tmp_path):
    out = build_normalized(_raw(tmp_path), tmp_path / "norm")
    a = _rows(out["assessment"])
    assert a["950860040003"]["SITEADDRESS"] == ""  # unit address is not in the open data
    assert a["950860040003"]["PROJECTADDRESS"] == "95-0231 MAHELU PL"
    assert a["170390240000"]["SITEADDRESS"] == "1234 TEST ST"
    assert a["170390240000"]["TAXYR"] == "2026"


def test_all_owners_kept_and_label_not_used_as_mailing(tmp_path):
    out = build_normalized(_raw(tmp_path), tmp_path / "norm")
    o = _rows(out["owners"])
    assert o["170390240000"]["OWNER"] == "LEE ANN / LEE BOB"
    assert o["870330140000"]["MAILADDR"] == ""


def test_end_to_end_screens_exclusion_and_tax_year(tmp_path, conn, cfg):
    out = build_normalized(_raw(tmp_path), tmp_path / "norm")
    holis.ingest_assessment(conn, out["assessment"], "holis_assessment", cfg.sources["holis_assessment"])
    holis.ingest_owners(conn, out["owners"], "holis_owners", cfg.sources["holis_owners"])
    by = {r["parcel_id"]: r["property_id"] for r in conn.execute("SELECT parcel_id, property_id FROM properties")}
    f = store.facts(conn, by["170390240000"])
    assert json.loads(f["owner_names"]["value"]) == ["LEE ANN", "LEE BOB"]
    assert f["assessed_land"]["effective_date"] == "2026"
    market = cfg.market("oahu")
    dhhl = screen_property(conn, by["870330140000"], market, today=date(2026, 12, 20))
    assert not dhhl.passed and any("HAWAIIAN HOME LANDS" in x for x in dhhl.failed)
    unit = screen_property(conn, by["950860040003"], market, today=date(2026, 12, 20))
    assert any("absentee" in s for s in unit.signals)  # Las Vegas PO box vs project address
    home = screen_property(conn, by["170390240000"], market, today=date(2026, 12, 20))
    assert not any("absentee" in s for s in home.signals)
