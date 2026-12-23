"""Load Honolulu assessment and owner tables exported as CSV from HOLIS open data.

No network access here on purpose: you download the CSVs (the source terms
are still being verified), and this module loads them idempotently. Column
names come from config/sources.yaml field_map, so a renamed column is a
config change, not a code change. Missing columns fail loudly.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from ..db import store
from ..normalize.address import address_key
from ..normalize.property_class import classify, tenure
from ..normalize.tmk import TMKError, parse_tmk


class SchemaMismatch(RuntimeError):
    pass


@dataclass
class IngestStats:
    rows: int = 0
    properties_touched: int = 0
    observations_written: int = 0
    rejected: list[tuple[int, str]] = field(default_factory=list)
    already_loaded: bool = False


def _num(v: Any) -> float | None:
    if v is None or (isinstance(v, float) and v != v):
        return None
    try:
        return float(str(v).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def _require_columns(df: pd.DataFrame, field_map: dict[str, str], required: list[str]) -> None:
    missing = [f"{k} -> {field_map.get(k)}" for k in required if field_map.get(k) not in df.columns]
    if missing:
        raise SchemaMismatch(
            "Columns not found in file: " + ", ".join(missing)
            + f". File has: {', '.join(map(str, df.columns[:40]))}. Update field_map in config/sources.yaml."
        )


def ingest_assessment(conn: sqlite3.Connection, path: Path, source_id: str, src: dict[str, Any],
                      market_id: str = "oahu", is_demo: bool = False) -> IngestStats:
    fm = src.get("field_map", {})
    kinds = src.get("kinds", {})
    conf = src.get("confidence", {})
    df = pd.read_csv(path, dtype=str, keep_default_na=False).replace({"": None})
    _require_columns(df, fm, ["tmk"])
    stats = IngestStats(rows=len(df))
    with conn:
        store.ensure_source(conn, source_id, src)
        record_id, is_new = store.register_record(conn, source_id, store.sha256_file(path), str(path), len(df), is_demo)
        if not is_new:
            stats.already_loaded = True
            return stats
        for i, row in df.iterrows():
            try:
                t = parse_tmk(row[fm["tmk"]])
            except TMKError as exc:
                stats.rejected.append((int(i) + 2, str(exc)))
                continue
            addr = row.get(fm.get("address", ""), None) if fm.get("address") in df.columns else None
            pid = store.upsert_property(conn, market_id, t.key, addr, address_key(addr), is_demo)
            stats.properties_touched += 1
            land = _num(row.get(fm.get("land_value"))) if fm.get("land_value") in df.columns else None
            bldg = _num(row.get(fm.get("building_value"))) if fm.get("building_value") in df.columns else None
            raw_class = row.get(fm.get("property_class")) if fm.get("property_class") in df.columns else None
            units = _num(row.get(fm.get("units"))) if fm.get("units") in df.columns else None
            values = {
                "tmk_display": (t.display(), "verified"),
                "raw_property_class": (raw_class, "verified"),
                "property_type": (classify(raw_class, t, int(units) if units else None), "calculated"),
                "tenure": (tenure(row.get(fm.get("tenure"))) if fm.get("tenure") in df.columns else None, "verified"),
                "assessed_land": (land, "verified"),
                "assessed_building": (bldg, "verified"),
                "assessed_total": ((land or 0) + (bldg or 0) if land is not None and bldg is not None else None, "calculated"),
                "year_built": (row.get(fm.get("year_built")) if fm.get("year_built") in df.columns else None, "verified"),
                "building_area_sqft": (_num(row.get(fm.get("building_area_sqft"))) if fm.get("building_area_sqft") in df.columns else None, "verified"),
                "units": (units, "verified"),
                "project_address": (row.get(fm.get("project_address")) if fm.get("project_address") in df.columns else None, "verified"),
                "region": (row.get(fm.get("region")) if fm.get("region") in df.columns else None, "calculated"),
                "neighborhood": (row.get(fm.get("neighborhood")) if fm.get("neighborhood") in df.columns else None, "calculated"),
                "address_source": (row.get(fm.get("address_source")) if fm.get("address_source") in df.columns else None, "verified"),
                "unit_number": (row.get(fm.get("unit_number")) if fm.get("unit_number") in df.columns else None, "verified"),
                "site_addresses": (row.get(fm.get("site_addresses")) if fm.get("site_addresses") in df.columns else None, "verified"),
            }
            if values["tenure"][0] == "unknown":
                values["tenure"] = (None, "unknown")
            ty = row.get(fm.get("tax_year")) if fm.get("tax_year") in df.columns else None
            for fld, (val, kind) in values.items():
                kind = kinds.get(fld, kind) if val is not None else kind
                if store.observe(conn, pid, fld, val, kind, record_id, effective_date=ty,
                                 confidence=conf.get(fld)):
                    stats.observations_written += 1
    return stats


def ingest_owners(conn: sqlite3.Connection, path: Path, source_id: str, src: dict[str, Any],
                  market_id: str = "oahu", is_demo: bool = False) -> IngestStats:
    """Owner names are public assessment data; we store name, type and mailing
    address only (to detect absentee ownership). No phones or emails."""
    fm = src.get("field_map", {})
    df = pd.read_csv(path, dtype=str, keep_default_na=False).replace({"": None})
    _require_columns(df, fm, ["tmk", "owner_name"])
    stats = IngestStats(rows=len(df))
    with conn:
        store.ensure_source(conn, source_id, src)
        record_id, is_new = store.register_record(conn, source_id, store.sha256_file(path), str(path), len(df), is_demo)
        if not is_new:
            stats.already_loaded = True
            return stats
        grouped: dict[str, list[dict[str, Any]]] = {}
        for i, row in df.iterrows():
            try:
                t = parse_tmk(row[fm["tmk"]])
            except TMKError as exc:
                stats.rejected.append((int(i) + 2, str(exc)))
                continue
            grouped.setdefault(t.key, []).append(row.to_dict())
        for key, rows in grouped.items():
            pid = store.upsert_property(conn, market_id, key, is_demo=is_demo)
            stats.properties_touched += 1
            names = []
            for r in rows:
                for nm in str(r.get(fm["owner_name"]) or "").split(" / "):
                    if nm.strip() and nm.strip() not in names:
                        names.append(nm.strip())
            mail = next((r.get(fm.get("mailing_address")) for r in rows if r.get(fm.get("mailing_address"))), None)
            otype = next((r.get(fm.get("owner_type")) for r in rows if r.get(fm.get("owner_type"))), None)
            for fld, val in (("owner_names", names or None), ("owner_mailing_address", mail), ("owner_type", otype)):
                if store.observe(conn, pid, fld, val, "verified", record_id):
                    stats.observations_written += 1
    return stats
