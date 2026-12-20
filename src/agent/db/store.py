"""Small repository layer: properties, observations with provenance, jobs."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from .connection import utcnow

KINDS = {"verified", "estimate", "calculated", "assumption", "unknown"}


def ensure_market(conn: sqlite3.Connection, market: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO markets (market_id, name, timezone, config_hash) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(market_id) DO UPDATE SET name=excluded.name, timezone=excluded.timezone, "
        "config_hash=excluded.config_hash",
        (market["market_id"], market["name"], market["timezone"], market.get("_hash")),
    )


def ensure_source(conn: sqlite3.Connection, source_id: str, src: dict[str, Any]) -> None:
    conn.execute(
        "INSERT INTO sources (source_id, name, url, terms, cost_per_call, approved) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(source_id) DO UPDATE SET name=excluded.name, url=excluded.url, terms=excluded.terms, "
        "cost_per_call=excluded.cost_per_call, approved=excluded.approved",
        (source_id, src.get("name", source_id), src.get("url"), src.get("terms"),
         float(src.get("cost_per_call", 0)), 1 if src.get("approved") else 0),
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def register_record(conn: sqlite3.Connection, source_id: str, digest: str, file_path: str | None,
                    row_count: int | None, is_demo: bool = False) -> tuple[int, bool]:
    """Return (record_id, is_new). Re-registering the same content returns the old id."""
    row = conn.execute("SELECT record_id FROM source_records WHERE sha256 = ?", (digest,)).fetchone()
    if row:
        return row["record_id"], False
    cur = conn.execute(
        "INSERT INTO source_records (source_id, retrieved_at, sha256, file_path, row_count, is_demo) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (source_id, utcnow(), digest, file_path, row_count, 1 if is_demo else 0),
    )
    return cur.lastrowid, True


def upsert_property(conn: sqlite3.Connection, market_id: str, parcel_id: str,
                    address: str | None = None, address_key: str | None = None,
                    is_demo: bool = False) -> int:
    row = conn.execute(
        "SELECT property_id, address FROM properties WHERE market_id = ? AND parcel_id = ?",
        (market_id, parcel_id),
    ).fetchone()
    if row:
        if address and address != row["address"]:
            conn.execute("UPDATE properties SET address = ?, address_key = ? WHERE property_id = ?",
                         (address, address_key, row["property_id"]))
        return row["property_id"]
    cur = conn.execute(
        "INSERT INTO properties (market_id, parcel_id, address, address_key, is_demo, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (market_id, parcel_id, address, address_key, 1 if is_demo else 0, utcnow()),
    )
    return cur.lastrowid


def observe(conn: sqlite3.Connection, property_id: int, field: str, value: Any, kind: str,
            record_id: int | None, effective_date: str | None = None,
            confidence: str | None = None) -> bool:
    """Record a field value. Returns False (no write) if the current value is identical,
    which makes re-ingesting the same data a no-op. A missing value is stored as kind 'unknown'."""
    if kind not in KINDS:
        raise ValueError(f"bad kind {kind}")
    if value is None or (isinstance(value, float) and value != value) or value == "":
        value, kind = None, "unknown"
    text = None if value is None else (json.dumps(value) if isinstance(value, (list, dict)) else str(value))
    cur = conn.execute(
        "SELECT observation_id, value, kind FROM observations "
        "WHERE property_id = ? AND field = ? AND superseded = 0",
        (property_id, field),
    ).fetchone()
    if cur and cur["value"] == text and cur["kind"] == kind:
        return False
    if cur:
        conn.execute("UPDATE observations SET superseded = 1 WHERE observation_id = ?", (cur["observation_id"],))
    conn.execute(
        "INSERT INTO observations (property_id, field, value, kind, record_id, effective_date, retrieved_at, confidence) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (property_id, field, text, kind, record_id, effective_date, utcnow(), confidence),
    )
    return True


def facts(conn: sqlite3.Connection, property_id: int) -> dict[str, sqlite3.Row]:
    rows = conn.execute("SELECT * FROM current_facts WHERE property_id = ?", (property_id,)).fetchall()
    return {r["field"]: r for r in rows}


def start_job(conn: sqlite3.Connection, job_type: str) -> int:
    with conn:
        cur = conn.execute("INSERT INTO jobs (job_type, status, started_at) VALUES (?, 'running', ?)",
                           (job_type, utcnow()))
    return cur.lastrowid


def finish_job(conn: sqlite3.Connection, job_id: int, status: str, error: str | None = None,
               checkpoint: str | None = None) -> None:
    with conn:
        conn.execute("UPDATE jobs SET status = ?, finished_at = ?, error_report = ?, checkpoint = ? WHERE job_id = ?",
                     (status, utcnow(), error, checkpoint, job_id))
