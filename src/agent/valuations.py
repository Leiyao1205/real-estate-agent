"""Estimated and negotiated values, each stored under its own type. There is no code path that
copies one price field into another: an ARV is never an asking price, an assessed value is never
a market value, and a maximum allowable offer is never a negotiated price."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from .db.connection import utcnow

VALUE_TYPES = ("as_is_market_value", "after_repair_value", "renovation_cost_estimate", "maximum_allowable_offer",
               "negotiated_purchase_price")
KINDS = ("verified", "estimate", "calculated", "assumption")


def record(conn: sqlite3.Connection, property_id: int, value_type: str, amount: float, kind: str, method: str,
           as_of: str, inputs: dict[str, Any] | None = None, confidence: str | None = None,
           is_demo: bool = False) -> int:
    if value_type not in VALUE_TYPES:
        raise ValueError(f"unknown value type {value_type!r}; use one of {VALUE_TYPES}")
    if kind not in KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    if not method or not method.strip():
        raise ValueError("every value needs a method (how it was derived)")
    if value_type == "negotiated_purchase_price" and kind != "verified":
        raise ValueError("a negotiated purchase price must come from a signed agreement (kind 'verified')")
    with conn:
        conn.execute("UPDATE valuations SET superseded=1 WHERE property_id=? AND value_type=? AND superseded=0",
                     (property_id, value_type))
        cur = conn.execute(
            "INSERT INTO valuations (property_id, value_type, amount, kind, method, inputs_json, confidence, as_of, "
            "created_at, is_demo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (property_id, value_type, float(amount), kind, method.strip(), json.dumps(inputs) if inputs else None,
             confidence, as_of, utcnow(), int(is_demo)))
    return cur.lastrowid


def price_fields(conn: sqlite3.Connection, property_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM property_price_fields WHERE property_id=?", (property_id,)).fetchone()
    return dict(row) if row else {}
