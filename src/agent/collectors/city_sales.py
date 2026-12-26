"""Oahu sales history from the City's Real Property Assessment sales file (records request, 2026-12-24).

Fixed-width, 50 bytes per line (layout from the Dept. of Finance 'SALES DATA LAYOUT'):
  1     island ('1' = Oahu)        2-13  TMK: zone, section, plat(3), parcel(3), CPR(4)
  14-23 sale date dd-MON-yy        24    sale type    26-35 amount (whole dollars)
  36-37 instrument                 38-39 validity code
Validity codes decide arm's length using the City's full code list (see VALID / INVALID / UNKNOWN);
the raw code is kept on every sale.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..db import store

SALE_TYPES = {"1": "land_only", "2": "land_and_building", "3": "lease_fee", "4": "leasehold", "5": "building_only"}
INSTRUMENTS = {"A": "as_on_fee", "D": "fee_conveyance", "L": "lease", "M": "as_on_lease"}
# Validity codes from the City's code list (Validation_Codes.docx, received 2026-12-24) and its email answers:
# 0A and 0B count as valid open-market sales; CV, HX and blank mean the sale was never coded (unknown).
VALID = {"0": "valid sale", "0A": "valid sale, price adjusted", "0B": "valid sale, City unable to verify",
         "10": "valid sale with multiple buildings", "11": "valid sale with multiple classes",
         "12": "valid sale with multiple parcels", "X": "valid sale (converted from MAS)"}
INVALID = {"1": "involved additional parcels", "1A": "subject to deed restriction", "1B": "subject to agreement of sale",
           "1C": "subject to special assessment", "1D": "government restrictions", "2": "not open market",
           "3": "changed after sale, single building", "33": "changed after sale, multiple buildings/classes/TMKs",
           "4": "related individuals or corporations", "4A": "nonprofit institution", "4B": "property exchange",
           "4C": "partial interest", "5": "liquidation or forced sale", "5A": "condemnation", "5B": "foreclosure",
           "5C": "judicial order, decree or proceeding", "6": "abnormal financing", "7": "other reasons",
           "7A": "nominal consideration", "7B": "no sale price or conveyance tax", "7C": "no sale price, exempt from conveyance tax",
           "7S": "short sale", "8": "developer sale", "9": "lease fee", "9A": "subject to lease"}
# Not coded either way: CV/HX are converted records the City says to treat as unknown; 7D means the City could not
# verify the sale, which says nothing about whether it was open-market, so it stays unknown too.
UNKNOWN = {"": "City left the validity code blank", "CV": "converted MAS sale, validity never coded",
           "HX": "converted MAS sale history, validity never coded", "7D": "City unable to verify (code 7D)"}


def classify_validity(code: str) -> tuple[int | None, str]:
    code = code.strip().upper()
    if code in VALID:
        return 1, f"City: {VALID[code]} (code {code})"
    if code in INVALID:
        return 0, f"City: {INVALID[code]} (code {code})"
    if code in UNKNOWN:
        return None, f"City: {UNKNOWN[code]}"
    return None, f"unrecognized City validity code {code}"


def resolve_duplicate_records(conn: sqlite3.Connection, days: int = 90) -> int:
    """The City often records one sale twice: once with a validity code and once as an uncoded CV/HX history row
    (same price, dates a few days apart). The uncoded copy takes the coded row's verdict."""
    n = 0
    rows = conn.execute(
        "SELECT u.transaction_id, c.arms_length, c.validity_code, c.sale_date FROM transactions u "
        "JOIN transactions c ON c.property_id = u.property_id AND c.price = u.price AND c.transaction_id != u.transaction_id "
        "AND c.arms_length IS NOT NULL AND ABS(julianday(c.sale_date) - julianday(u.sale_date)) <= ? "
        "WHERE u.arms_length IS NULL "
        "ORDER BY u.transaction_id, ABS(julianday(c.sale_date) - julianday(u.sale_date))", (days,)).fetchall()
    seen = set()
    for tid, flag, code, d in rows:
        if tid in seen:
            continue
        seen.add(tid)
        conn.execute("UPDATE transactions SET arms_length=?, arms_length_reason=? WHERE transaction_id=?",
                     (flag, f"City: same sale also recorded {d} with code {code}", tid))
        n += 1
    return n


def reclassify(conn: sqlite3.Connection) -> dict[str, int]:
    """Re-apply the code table to sales already loaded from the City file (after a code-table change)."""
    stats: dict[str, int] = defaultdict(int)
    ids = [r[0] for r in conn.execute("SELECT record_id FROM source_records WHERE source_id='city_sales_oahu'")]
    with conn:
        for tid, code, price, old in conn.execute(
                f"SELECT transaction_id, COALESCE(validity_code, ''), price, arms_length FROM transactions "
                f"WHERE record_id IN ({','.join('?' * len(ids))})", ids).fetchall():
            flag, reason = classify_validity(code)
            if price < 1000:
                flag, reason = 0, "nominal price (under $1,000)"
            conn.execute("UPDATE transactions SET arms_length=?, arms_length_reason=? WHERE transaction_id=?",
                         (flag, reason, tid))
            stats["changed" if flag != old else "unchanged"] += 1
        stats["uncoded_copies_of_coded_sales"] = resolve_duplicate_records(conn)
    return dict(stats)


def _date(s: str) -> str | None:
    try:
        d = datetime.strptime(s.strip().title(), "%d-%b-%y").date()
    except ValueError:
        return None
    if d.year > date.today().year:  # two-digit years: '84' parses as 2084
        d = d.replace(year=d.year - 100)
    return d.isoformat()


def parse_line(line: str) -> dict[str, Any] | None:
    line = line.rstrip("\r\n")
    if len(line) < 39 or line[0] != "1" or not line[1:13].isdigit():
        return None
    amt = line[25:35].strip()
    return {"parcel": line[1:13], "date": _date(line[13:23]), "sale_type": line[23:24].strip(),
            "price": float(amt) if amt.isdigit() else None, "instrument": line[35:37].strip(),
            "validity": line[37:39].strip()}


def ingest(conn: sqlite3.Connection, path: Path, source_id: str, src: dict[str, Any],
           market_id: str = "oahu") -> dict[str, int]:
    stats = defaultdict(int)
    with conn:
        store.ensure_source(conn, source_id, src)
        record_id, is_new = store.register_record(conn, source_id, store.sha256_file(path), str(path), None, False)
        if not is_new:
            stats["already_loaded"] = 1
            return dict(stats)
        pids = {r["parcel_id"]: r["property_id"] for r in
                conn.execute("SELECT parcel_id, property_id FROM properties WHERE market_id=?", (market_id,))}
        last_transfer: dict[int, str] = {}
        rows = []
        with open(path, "r", encoding="latin-1") as fh:
            for line in fh:
                stats["lines"] += 1
                r = parse_line(line)
                if r is None or r["date"] is None:
                    stats["unreadable"] += 1
                    continue
                if r["validity"] == "99":
                    stats["duplicate_rows_skipped"] += 1
                    continue
                pid = pids.get(r["parcel"])
                if pid is None:
                    stats["parcel_not_in_database"] += 1
                    continue
                if r["instrument"] in INSTRUMENTS and r["date"] > last_transfer.get(pid, ""):
                    last_transfer[pid] = r["date"]
                if not r["price"]:
                    stats["no_price"] += 1
                    continue
                flag, reason = classify_validity(r["validity"])
                if r["price"] < 1000:
                    flag, reason = 0, "nominal price (under $1,000)"
                rows.append((0 if flag == 1 else 1 if flag is None else 2, pid, r["date"], r["price"],
                             flag, reason, SALE_TYPES.get(r["sale_type"], r["sale_type"] or None),
                             INSTRUMENTS.get(r["instrument"], r["instrument"] or None), r["validity"] or None))
        rows.sort(key=lambda x: x[0])  # if the same sale appears twice, keep the City-validated row
        for _, pid, d, price, flag, reason, stype, instr, code in rows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions (property_id, sale_date, price, arms_length, arms_length_reason, "
                "record_id, sale_type, instrument, validity_code) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, d, price, flag, reason, record_id, stype, instr, code))
            stats["sales_loaded" if cur.rowcount else "same_sale_repeated"] += 1
        for pid, d in last_transfer.items():
            if store.observe(conn, pid, "last_transfer_date", d, "verified", record_id):
                stats["transfer_dates"] += 1
        stats["uncoded_copies_of_coded_sales"] = resolve_duplicate_records(conn)
        conn.execute("UPDATE source_records SET row_count=? WHERE record_id=?", (stats["lines"], record_id))
    return dict(stats)
