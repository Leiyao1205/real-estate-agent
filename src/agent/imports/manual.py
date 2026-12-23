"""Import listings and sales you collect by hand.

listings.csv columns: tmk or address (at least one), price, days_on_market,
                      status, url, notes, observed_on (YYYY-MM-DD, optional)
sales.csv columns:    tmk, sale_date (YYYY-MM-DD), price, deed_ref (optional)

Rows that cannot be matched to a known parcel are reported, never guessed.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
from pydantic import BaseModel, Field, ValidationError, field_validator

from ..db import store
from ..normalize.address import address_key, match_score
from ..normalize.tmk import TMKError, parse_tmk

MATCH_THRESHOLD = 92.0


class ListingRow(BaseModel):
    tmk: str | None = None
    address: str | None = None
    price: float = Field(gt=0)
    days_on_market: int | None = Field(default=None, ge=0)
    status: str | None = "active"
    url: str | None = None
    notes: str | None = None
    observed_on: date | None = None


class SaleRow(BaseModel):
    tmk: str
    sale_date: date
    price: float = Field(ge=0)
    deed_ref: str | None = None

    @field_validator("sale_date")
    @classmethod
    def not_future(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("sale date is in the future")
        return v


@dataclass
class ImportStats:
    imported: int = 0
    duplicates: int = 0
    unmatched: list[tuple[int, str]] = field(default_factory=list)
    invalid: list[tuple[int, str]] = field(default_factory=list)


def _clean(d: dict) -> dict:
    return {k: (None if (v is None or (isinstance(v, float) and v != v) or v == "") else v) for k, v in d.items()}


def resolve_property(conn: sqlite3.Connection, market_id: str, tmk: str | None, address: str | None) -> tuple[int | None, str]:
    if tmk:
        try:
            key = parse_tmk(tmk).key
        except TMKError as exc:
            return None, f"bad TMK: {exc}"
        row = conn.execute("SELECT property_id FROM properties WHERE market_id=? AND parcel_id=?",
                           (market_id, key)).fetchone()
        return (row["property_id"], "tmk") if row else (None, "TMK not in database")
    if address:
        k = address_key(address)
        row = conn.execute("SELECT property_id FROM properties WHERE market_id=? AND address_key=?",
                           (market_id, k)).fetchone()
        if row:
            return row["property_id"], "address exact"
        house = (k or "").split(" ", 1)[0]
        best, best_score, n_good = None, 0.0, 0
        for cand in conn.execute("SELECT property_id, address FROM properties WHERE market_id=? AND address_key LIKE ?",
                                 (market_id, f"{house} %")):
            s = match_score(address, cand["address"])
            n_good += s >= MATCH_THRESHOLD
            if s > best_score:
                best, best_score = cand["property_id"], s
        if best and best_score >= MATCH_THRESHOLD and n_good > 1:
            return None, f"ambiguous: {n_good} parcels match this address"
        if best and best_score >= MATCH_THRESHOLD:
            return best, f"address fuzzy {best_score:.0f}"
        return None, f"no confident address match (best {best_score:.0f})"
    return None, "row has neither tmk nor address"


def import_listings(conn: sqlite3.Connection, path: Path, market_id: str = "oahu",
                    source_id: str = "manual_listings") -> ImportStats:
    df = pd.read_csv(path, dtype=str)
    stats = ImportStats()
    with conn:
        record_id, _ = store.register_record(conn, source_id, store.sha256_file(path), str(path), len(df))
        for i, raw in enumerate(df.to_dict("records"), start=2):
            try:
                row = ListingRow(**_clean(raw))
            except ValidationError as exc:
                stats.invalid.append((i, exc.errors()[0]["msg"]))
                continue
            pid, how = resolve_property(conn, market_id, row.tmk, row.address)
            if pid is None:
                stats.unmatched.append((i, how))
                continue
            observed = (row.observed_on or date.today()).isoformat()
            cur = conn.execute(
                "INSERT OR IGNORE INTO listings (property_id, status, price, days_on_market, url, notes, observed_at, record_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, row.status, row.price, row.days_on_market, row.url, row.notes, observed, record_id),
            )
            if cur.rowcount:
                stats.imported += 1
            else:
                stats.duplicates += 1
    return stats


def arms_length(conn: sqlite3.Connection, property_id: int, price: float) -> tuple[int | None, str]:
    """Conservative screen: obviously non-market sales are excluded from comps."""
    if price < 1000:
        return 0, "nominal price (under $1,000)"
    row = conn.execute("SELECT value FROM current_facts WHERE property_id=? AND field='assessed_total'",
                       (property_id,)).fetchone()
    if row and row["value"]:
        assessed = float(row["value"])
        if assessed > 0 and price < 0.4 * assessed:
            return 0, f"price under 40% of assessed value ({price:,.0f} vs {assessed:,.0f})"
        return 1, "passes price checks; relationship of parties unknown"
    return None, "no assessed value to compare"


def import_sales(conn: sqlite3.Connection, path: Path, market_id: str = "oahu") -> ImportStats:
    df = pd.read_csv(path, dtype=str)
    stats = ImportStats()
    with conn:
        record_id, _ = store.register_record(conn, "manual_sales", store.sha256_file(path), str(path), len(df))
        for i, raw in enumerate(df.to_dict("records"), start=2):
            try:
                row = SaleRow(**_clean(raw))
            except ValidationError as exc:
                stats.invalid.append((i, exc.errors()[0]["msg"]))
                continue
            pid, how = resolve_property(conn, market_id, row.tmk, None)
            if pid is None:
                stats.unmatched.append((i, how))
                continue
            flag, reason = arms_length(conn, pid, row.price)
            cur = conn.execute(
                "INSERT OR IGNORE INTO transactions (property_id, sale_date, price, deed_ref, arms_length, arms_length_reason, record_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (pid, row.sale_date.isoformat(), row.price, row.deed_ref, flag, reason, record_id),
            )
            if cur.rowcount:
                stats.imported += 1
            else:
                stats.duplicates += 1
    return stats
