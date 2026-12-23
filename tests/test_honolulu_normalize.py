"""Accuracy rules found by checking parcels against the City's official parcel pages."""
import csv
import gzip
import json
from datetime import date

from agent.collectors import holis
from agent.collectors.honolulu import build_normalized, choose_address, display_number, unit_label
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
    assert a["950860040003"]["PROJECTADDRESS"] == "95-231 MAHELU PL or 95-208 MAHELU PL"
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


# Cases from the owner's 20-parcel check against the official pages (2026-12-23).
def test_display_number_drops_leading_zero():
    assert display_number("94-0389") == "94-389"
    assert display_number("95-1246") == "95-1246"
    assert display_number("61B") == "61B"
    assert display_number("3725") == "3725"


def test_unit_and_lot_labels():
    assert unit_label("1706") == "APT 1706"
    assert unit_label("LOT 17") == "LOT 17"
    assert unit_label("0") == "" and unit_label(None) == ""


def test_single_point_gets_unit_or_lot():
    assert choose_address(["95-1246 AHOKA ST"], "LOT 17", False, None) == ("95-1246 AHOKA ST LOT 17", "")
    assert choose_address(["2525 DATE ST"], "1706", True, None) == ("2525 DATE ST APT 1706", "")


def test_two_points_resolved_by_owner_mailing():
    pts = ["3725 MANINI WAY", "3727 MANINI WAY"]
    assert choose_address(pts, "", False, "3727 MANINI WAY HONOLULU HI 96816") == ("3727 MANINI WAY", "")
    site, note = choose_address(pts, "", False, "PO BOX 1 LAS VEGAS NV 89101")
    assert site == "" and note == "3725 MANINI WAY or 3727 MANINI WAY"


def test_plain_number_preferred_over_letter_suffix():
    assert choose_address(["61B MIKIMIKI PL", "61 MIKIMIKI PL"], "", False, None) == ("61 MIKIMIKI PL", "")


def test_condo_with_several_buildings_is_not_guessed():
    pts = ["1556 KEEAUMOKU ST", "1560 KEEAUMOKU ST", "1335 WILDER AVE", "1355 WILDER AVE"]
    site, note = choose_address(pts, "304", True, "1631 KAPIOLANI BLVD APT 1101 HONOLULU HI 96814")
    assert site == "" and note.startswith("APT 304 in a building at 1556 KEEAUMOKU ST")
    # owner lives in this very unit: mailing street and unit both match
    assert choose_address(pts, "304", True, "1335 WILDER AVE APT 304 HONOLULU HI 96822") == ("1335 WILDER AVE APT 304", "")
    # owner lives in another unit of the complex: not enough
    assert choose_address(pts, "304", True, "1335 WILDER AVE APT 101 HONOLULU HI 96822")[0] == ""


def test_trustee_duplicate_name_dropped(tmp_path):
    raw = _raw(tmp_path)
    raw["ownertype"] = _gz(tmp_path / "ot2.jsonl.gz", [
        {"parid": "170390240000", "owntype_desc": "Fee Owner", "taxbillown1": "WUTO,CINDY L L TR"},
        {"parid": "170390240000", "owntype_desc": None, "taxbillown1": "WUTO,CINDY L L"},
        {"parid": "950860040003", "owntype_desc": "Fee Owner", "taxbillown1": "DING,ZONGMING"},
        {"parid": "950860040003", "owntype_desc": None, "taxbillown1": "LIU,FEI"}])
    o = _rows(build_normalized(raw, tmp_path / "n2")["owners"])
    assert o["170390240000"]["OWNER"] == "WUTO,CINDY L L TR"
    assert o["950860040003"]["OWNER"] == "DING,ZONGMING / LIU,FEI"  # a different person stays


def test_city_location_address_preferred(tmp_path):
    raw = _raw(tmp_path)
    raw["location_addresses"] = _gz(tmp_path / "loc.jsonl.gz", [
        {"parid": "950860040003", "taxyr": 2024, "merged_address": "95-208 MAHELU PL LOT #56"}])
    a = _rows(build_normalized(raw, tmp_path / "n3")["assessment"])
    assert a["950860040003"]["SITEADDRESS"] == "95-208 MAHELU PL LOT #56"  # the official page's address
    assert a["950860040003"]["ADDRESSSOURCE"] == "city_location_address"
    assert a["170390240000"]["ADDRESSSOURCE"] == "address_points"  # not in the City table: fallback
