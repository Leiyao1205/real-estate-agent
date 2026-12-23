"""Record your decisions. Gates in later phases check this table before acting."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from .db.connection import utcnow

VALID = {"approve", "reject", "investigate", "watch"}


def record(conn: sqlite3.Connection, target_type: str, target_id: str, decision: str,
           reason: str | None = None) -> int:
    decision = decision.strip().lower()
    if decision not in VALID:
        raise ValueError(f"decision must be one of {sorted(VALID)}")
    with conn:
        cur = conn.execute(
            "INSERT INTO human_decisions (target_type, target_id, decision, reason, decided_at) VALUES (?, ?, ?, ?, ?)",
            (target_type, str(target_id), decision, reason, utcnow()),
        )
    return cur.lastrowid


def latest(conn: sqlite3.Connection, target_type: str, target_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM human_decisions WHERE target_type=? AND target_id=? ORDER BY decision_id DESC LIMIT 1",
        (target_type, str(target_id)),
    ).fetchone()


def import_from_workbook(conn: sqlite3.Connection, xlsx: Path) -> tuple[int, list[str]]:
    """Read every candidate sheet (shortlist, outside price range, leasehold research); rows with a
    Decision value become decision records."""
    sheets = pd.read_excel(xlsx, sheet_name=None, dtype=str)
    df = pd.concat([d for name, d in sheets.items() if "Decision" in d.columns and "Property ID" in d.columns],
                   ignore_index=True) if sheets else pd.DataFrame()
    count, problems = 0, []
    for _, row in df.iterrows():
        d = row.get("Decision")
        if not isinstance(d, str) or not d.strip():
            continue
        try:
            prev = latest(conn, "property", row["Property ID"])
            reason = row.get("Decision reason") if isinstance(row.get("Decision reason"), str) else None
            if prev and prev["decision"] == d.strip().lower() and (prev["reason"] or None) == reason:
                continue  # already recorded; importing twice changes nothing
            record(conn, "property", row["Property ID"], d, reason)
            count += 1
        except ValueError as exc:
            problems.append(f"property {row.get('Property ID')}: {exc}")
    return count, problems
