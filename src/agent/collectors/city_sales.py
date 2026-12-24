"""Oahu sales history from the City's Real Property Assessment sales file (records request, 2026-12-24).

Fixed-width, 50 bytes per line (layout from the Dept. of Finance 'SALES DATA LAYOUT'):
  1     island ('1' = Oahu)        2-13  TMK: zone, section, plat(3), parcel(3), CPR(4)
  14-23 sale date dd-MON-yy        24    sale type    26-35 amount (whole dollars)
  36-37 instrument                 38-39 validity code
Validity codes decide arm's length; codes with a letter suffix (e.g. '7B', '0A') are not in the layout,
so the number decides and the raw code is kept.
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
INVALID = {"1": "involved additional parcels", "2": "not open market", "3": "property changed after sale",
           "4": "related individuals or corporations", "5": "liquidation or forced sale", "6": "abnormal financing",
           "7": "other reasons (City)", "8": "developer sale", "9": "lease fee sale"}
VALID = {"0": "City: valid sale", "10": "City: valid sale, multiple buildings", "11": "City: valid sale, multiple classes",
         "12": "City: valid sale, multiple parcels", "X": "City: valid (sales history)"}


def classify_validity(code: str) -> tuple[int | None, str]:
    code = code.strip().upper()
    if not code or code in ("CV", "HX"):
        return None, "City has not coded this sale's validity" if not code else "City CAMA sales history (validity not coded)"
    if code in VALID:
        return 1, VALID[code]
    base = code.rstrip("ABCDEFGHIJKLMNOPQRSTUVWYZ") or code
    if base in VALID:
        return 1, VALID[base] + f" (code {code})"
    if base in INVALID:
        return 0, f"City: {INVALID[base]} (code {code})"
    return None, f"unrecognized City validity code {code}"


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
        conn.execute("UPDATE source_records SET row_count=? WHERE record_id=?", (stats["lines"], record_id))
    return dict(stats)
