"""Data quality report and human verification sampling.

Every load should be followed by `agent quality`. It measures coverage,
internal conflicts and freshness, and writes a random sample of parcels with
links to the City's official parcel pages so a person can check the agent's
values by hand. `agent import-verification` reads the filled sample back and
records a per-field match rate, which is the honest measure of data accuracy.
"""
from __future__ import annotations

import csv
import json
import random
import sqlite3
from datetime import date
from pathlib import Path

import pandas as pd

from .db.connection import utcnow

QPUB = "https://qpublic.schneidercorp.com/Application.aspx?AppID=1045&PageTypeID=4&KeyValue={parid}"
CHECK_FIELDS = ["address", "owner", "assessed_land", "assessed_building", "tenure", "last_sale"]


OAHU_CAVEATS = [
              "- Tenure is inferred: a parcel is marked leasehold when any owner row is a lessee. Confidence medium.",
              "- Property type comes from zoning (last valued 2009) plus the CPR unit number. Confidence medium.",
              "- Sales history comes from the City's sales file (records request, received 2026-12-24; sales 1984 to Nov 2026). "
              "Arm's length follows the City's validity code list (received 2026-12-24): 0, 0A, 0B, 10, 11, 12 and X are valid; "
              "1-9 with their letter variants and 33 are not; CV, HX, blank and 7D (City unable to verify) are unknown. Leasehold and lease-fee sales are tagged by sale type "
              "and must not be used as fee-simple comps. 21 malformed rows in the City file were skipped.",
              "- Addresses come first from the City's location-address table (PropertyReportInfo 'CPR Unit', tax year "
              "2024), which matched the official parcel page on every parcel checked, including condo unit numbers. "
              "Parcels created after 2024 fall back to City address points written as the parcel pages write them; "
              "when a lot has several points and the owner's tax-bill address doesn't settle it, the candidates are shown.",
              "- Submarkets use the Honolulu Board of Realtors neighborhood polygons the City publishes (updated 2012); "
              "a parcel is placed by its first address point. Parcels without an address point are unassigned.",
              "- Owner tables are the 2027 roll; assessed values are the tax year shown below.",
              "- Assessed values are the tax year shown below. The City's official parcel pages already show the next "
              "tax year (2027), so values here can differ from the official page until the open data updates.",
              "- Excluded as not open-market: Hawaiian Home Lands, State, City and federal ownership (config/markets/oahu.yaml).",
              "- Owner names list every name on the City owner table, except a name with no role that repeats another "
              "owner's name minus TR (the same person as trustee); mailing address is the tax-bill address.",
]

WORCESTER_CAVEATS = [
    "- Source: MassGIS Level 3 assessor parcels (statewide standard), one row per parcel with the town's "
    "assessed values (fiscal year shown below), owner, mailing address, building facts and the LATEST recorded sale only.",
    "- Latest sale has no arm's-length code: a sale under $1,000 is marked non-market, any other sale is 'unknown' "
    "until checked. Earlier sales of the same parcel are not in this source.",
    "- Property type comes from the Massachusetts use code (101 single-family, 102 condo, 104 two-family, "
    "105 three-family). Four-unit buildings use code 111 (4-8 units) and are not loaded yet.",
    "- Assessed improvements = main building + extra features/outbuildings (MassGIS BLDG_VAL + OTHER_VAL), which is "
    "the 'Improvements' figure on Vision (gis.vgsi.com) assessor pages; the two parts are also kept separately. "
    "Owner's check 2026-12-23: all 9 building-value mismatches had extra features; one Auburn parcel matched the "
    "main-building figure instead, so compare both columns for Auburn.",
    "- Tenure is assumed fee simple (residential leasehold is rare in Massachusetts); confidence medium.",
    "- Worcester city neighborhoods are not defined yet; ZIP code stands in as a provisional neighborhood.",
]

def _one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()[0]


def quality_report(conn: sqlite3.Connection, market_id: str = "oahu") -> tuple[str, dict]:
    total = _one(conn, "SELECT COUNT(*) FROM properties WHERE market_id=? AND is_demo=0", market_id)
    if total == 0:
        return "No live properties loaded.", {}

    def coverage(field):
        return _one(conn, "SELECT COUNT(*) FROM current_facts f JOIN properties p USING(property_id) "
                          "WHERE p.market_id=? AND p.is_demo=0 AND f.field=? AND f.value IS NOT NULL", market_id, field)

    cov = {
        "Assessed land value": coverage("assessed_land"),
        "Assessed building value": coverage("assessed_building"),
        "Address (any source)": _one(conn, "SELECT COUNT(*) FROM properties WHERE market_id=? AND is_demo=0 AND address IS NOT NULL", market_id),
        "Address from the City location-address table (matches official pages)": _one(conn, "SELECT COUNT(*) FROM current_facts WHERE property_id IN (SELECT property_id FROM properties WHERE market_id=? AND is_demo=0) AND field='address_source' AND value='city_location_address'", market_id),
        "Address from address points (not in City table)": _one(conn, "SELECT COUNT(*) FROM current_facts WHERE property_id IN (SELECT property_id FROM properties WHERE market_id=? AND is_demo=0) AND field='address_source' AND value='address_points'", market_id),
        "Submarket assigned": _one(conn, "SELECT COUNT(*) FROM current_facts WHERE property_id IN (SELECT property_id FROM properties WHERE market_id=? AND is_demo=0) AND field='region' AND value IS NOT NULL", market_id),
        "Owner name": coverage("owner_names"),
        "Owner mailing address": coverage("owner_mailing_address"),
        "Land tenure (fee or leasehold)": coverage("tenure"),
        "Property type known": _one(conn, "SELECT COUNT(*) FROM current_facts f JOIN properties p USING(property_id) WHERE p.market_id=? AND p.is_demo=0 AND f.field='property_type' AND f.value!='unknown'", market_id),
        "Last recorded sale": _one(conn, "SELECT COUNT(DISTINCT t.property_id) FROM transactions t JOIN properties p USING(property_id) WHERE p.market_id=? AND p.is_demo=0", market_id),
    }
    conflicts_extra = {
        "Asking price under 40% or over 250% of total assessed (non-leasehold; check new construction or a wrong match)": _one(conn, """
            SELECT COUNT(*) FROM property_price_fields v JOIN properties p USING(property_id)
            WHERE p.market_id=? AND v.current_asking_price IS NOT NULL AND v.total_assessed_value > 0
              AND (v.current_asking_price < 0.4 * v.total_assessed_value OR v.current_asking_price > 2.5 * v.total_assessed_value)
              AND COALESCE((SELECT value FROM current_facts f WHERE f.property_id=v.property_id AND f.field='tenure'), '') != 'leasehold'""", market_id),
        "Properties with a current asking price": _one(conn, "SELECT COUNT(*) FROM property_price_fields v JOIN properties p USING(property_id) WHERE p.market_id=? AND v.current_asking_price IS NOT NULL", market_id),
    }
    if market_id != "oahu":
        for k in [k for k in cov if "City location-address" in k or "address points" in k]:
            cov.pop(k)
    conflicts = {**conflicts_extra,
        "Owner record but no assessment record": total - coverage("assessed_land"),
        "Assessment record but no owner record": total - coverage("owner_names"),
        "Building value > 0 on land assessed at $0": _one(conn, """
            SELECT COUNT(*) FROM current_facts b JOIN current_facts l ON l.property_id=b.property_id
            WHERE b.field='assessed_building' AND l.field='assessed_land' AND CAST(b.value AS REAL)>0 AND CAST(l.value AS REAL)=0
              AND b.property_id IN (SELECT property_id FROM properties WHERE market_id=?)""", market_id),
        "Assessed total of $0 (exempt or placeholder parcels)": _one(conn, "SELECT COUNT(*) FROM current_facts WHERE property_id IN (SELECT property_id FROM properties WHERE market_id=? AND is_demo=0) AND field='assessed_total' AND CAST(value AS REAL)=0", market_id),
        "Exact address ambiguous (several City address points on the lot; candidates shown)": _one(conn, "SELECT COUNT(*) FROM current_facts WHERE property_id IN (SELECT property_id FROM properties WHERE market_id=? AND is_demo=0) AND field='project_address' AND value IS NOT NULL", market_id),
    }
    sources = conn.execute("""SELECT s.name, MAX(sr.retrieved_at) AS retrieved, SUM(sr.row_count) AS rows
                              FROM source_records sr JOIN sources s USING(source_id) WHERE sr.is_demo=0
                              GROUP BY s.name ORDER BY retrieved DESC""").fetchall()
    taxyrs = conn.execute("SELECT effective_date, COUNT(*) FROM observations WHERE field='assessed_land' AND superseded=0 GROUP BY 1").fetchall()
    ver = conn.execute("SELECT v.field, SUM(v.matches), COUNT(*) FROM verification_checks v JOIN properties p "
                       "USING(property_id) WHERE p.market_id=? GROUP BY v.field", (market_id,)).fetchall()

    pct = lambda n: f"{n:,} ({n / total:.1%})"
    lines = [f"# Data quality report, {date.today().isoformat()}", "", f"Live properties: **{total:,}**", "",
             "## Coverage", "", "| Field | Properties with a value |", "|---|---|"]
    lines += [f"| {k} | {pct(v)} |" for k, v in cov.items()]
    lines += ["", "## Conflicts and caveats", "", "| Check | Count |", "|---|---|"]
    lines += [f"| {k} | {v:,} |" for k, v in conflicts.items()]
    caveats = OAHU_CAVEATS if market_id == "oahu" else WORCESTER_CAVEATS
    lines += ["", "Known limits of these sources:"] + caveats + [
              "", "## Freshness", "", "| Source | Last retrieved | Rows |", "|---|---|---|"]
    lines += [f"| {r['name']} | {r['retrieved']} | {r['rows']:,} |" for r in sources]
    lines += ["", "Assessment tax years: " + ", ".join(f"{t or 'unknown'} ({n:,})" for t, n in taxyrs), ""]
    lines += ["## Human verification against official parcel pages", ""]
    if ver:
        lines += ["| Field | Matched | Checked | Match rate |", "|---|---|---|---|"]
        lines += [f"| {f} | {m} | {n} | {m / n:.0%} |" for f, m, n in ver]
    else:
        lines += ["No verification results imported yet. Fill in verification_sample.csv and run "
                  "`agent import-verification <file>`."]
    stats = {"total": total, **cov, **conflicts}
    return "\n".join(lines) + "\n", stats


def write_sample(conn: sqlite3.Connection, path: Path, n: int = 20, seed: int | None = None,
                 market_id: str = "oahu") -> Path:
    """Random sample of screened-in parcels, for checking against the City's pages."""
    run = conn.execute("SELECT MAX(s.run_id) FROM screen_results s JOIN properties p USING(property_id) "
                       "WHERE p.market_id=?", (market_id,)).fetchone()[0]
    ids = [r[0] for r in conn.execute(
        "SELECT s.property_id FROM screen_results s JOIN properties p USING(property_id) "
        "WHERE s.run_id=? AND s.passed=1 AND COALESCE(s.category, 'shortlist')='shortlist' AND p.is_demo=0 AND p.market_id=? "
        # parcels without a confirmed address cannot be looked up reliably, so they are not sampled
        "AND p.address IS NOT NULL AND NOT EXISTS (SELECT 1 FROM current_facts f WHERE f.property_id=p.property_id "
        "AND f.field='address_source' AND f.value='ambiguous')", (run, market_id))]
    rng = random.Random(seed)
    chosen = rng.sample(ids, min(n, len(ids)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["property_id", "tmk", "official_page", "our_address", "our_owner", "our_assessed_land",
                    "our_assessed_building", "our_tenure", "our_tax_year", "our_last_sale", "our_last_recorded_transfer"] + [f"{f}_matches (Y/N)" for f in CHECK_FIELDS] + ["notes"])
        for pid in chosen:
            p = conn.execute("SELECT parcel_id, address FROM properties WHERE property_id=?", (pid,)).fetchone()
            rows = list(conn.execute(
                "SELECT field, value, effective_date FROM current_facts WHERE property_id=?", (pid,)))
            f = {r["field"]: r["value"] for r in rows}
            year = next((r["effective_date"] for r in rows if r["field"] == "assessed_land"), None)
            owners = f.get("owner_names")
            if owners and owners.startswith("["):
                owners = "; ".join(json.loads(owners))
            addr = p["address"] or (f"{f['project_address']} (exact address not in open data; read it on the official page)"
                                    if f.get("project_address") else "UNKNOWN")
            pf = conn.execute("SELECT last_sale_date, last_sale_price, last_sale_arms_length FROM property_price_fields "
                              "WHERE property_id=?", (pid,)).fetchone()
            last = (f"{pf['last_sale_date']} ${pf['last_sale_price']:,.0f} ({pf['last_sale_arms_length']})"
                    if pf and pf["last_sale_date"] else "no market sale on file")
            tr = conn.execute("SELECT sale_date, price, arms_length_reason FROM transactions WHERE property_id=? "
                              "ORDER BY sale_date DESC, price DESC LIMIT 1", (pid,)).fetchone()
            transfer = f"{tr['sale_date']} ${tr['price']:,.0f} - {tr['arms_length_reason']}" if tr else "none on file"
            w.writerow([pid, f.get("tmk_display"), (QPUB.format(parid=p["parcel_id"]) if market_id == "oahu" else "town assessor's online database (search by address)"), addr,
                        owners, f.get("assessed_land"), f.get("assessed_building"),
                        f.get("tenure") or "UNKNOWN", year, last, transfer] + [""] * (len(CHECK_FIELDS) + 1))
    return path


def import_verification(conn: sqlite3.Connection, path: Path) -> tuple[int, dict[str, tuple[int, int]]]:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    n = 0
    our = {"address": "our_address", "owner": "our_owner", "assessed_land": "our_assessed_land",
           "assessed_building": "our_assessed_building", "tenure": "our_tenure",
           "last_sale": "our_last_sale"}
    with conn:
        for _, row in df.iterrows():
            for fld in CHECK_FIELDS:
                v = row.get(f"{fld}_matches (Y/N)", "").strip().upper()[:1]
                if v not in ("Y", "N"):
                    continue
                conn.execute("INSERT OR REPLACE INTO verification_checks (property_id, field, agent_value, matches, note, checked_at, sample_file) "
                             "VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (int(row["property_id"]), fld, row.get(our[fld]), 1 if v == "Y" else 0,
                              row.get("notes") or None, utcnow(), path.name))
                n += 1
    rates = {f: (m, c) for f, m, c in conn.execute(
        "SELECT v.field, SUM(v.matches), COUNT(*) FROM verification_checks v WHERE v.sample_file=? GROUP BY v.field",
        (path.name,))}
    return n, rates
