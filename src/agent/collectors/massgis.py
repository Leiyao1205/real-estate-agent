"""Worcester-area parcels from MassGIS Level 3 Assessors' Parcels (free, official state GIS service).

Verified 2026-12-23: the FeatureServer accepts exact filters on TOWNID_UC ('<town id>_<use code>');
other filters time out. maxRecordCount 2000. Each row is one parcel with the town's assessed values,
owner, mailing address, building facts and the LATEST recorded sale only (no arm's-length code).
"""
from __future__ import annotations

import gzip
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from ..db import store
from ..normalize.address import address_key

URL = ("https://services1.arcgis.com/hGdibHYSPO59RG1h/ArcGIS/rest/services/"
       "Massachusetts_Property_Tax_Parcels/FeatureServer/0/query")
FIELDS = ("PROP_ID,LOC_ID,TOWN_ID,SITE_ADDR,CITY,ZIP,USE_CODE,USE_DESC,FY,LAND_VAL,BLDG_VAL,OTHER_VAL,TOTAL_VAL,"
          "LS_DATE,LS_PRICE,LS_BOOK,LS_PAGE,OWNER1,OWN_ADDR,OWN_CITY,OWN_STATE,OWN_ZIP,YEAR_BUILT,RES_AREA,"
          "UNITS,STYLE,NUM_ROOMS,LOT_SIZE,ZONING,TOWNID_UC")
# Massachusetts use codes for the property types we research. Towns write them as 3 or 4 digits.
USE_TYPES = {"101": ("single_family", 1), "102": ("condo", 1), "104": ("multi_unit", 2), "105": ("multi_unit", 3)}
PAGE = 2000


def _get(client: httpx.Client, params: dict[str, Any], tries: int = 4) -> dict[str, Any]:
    delay = 2.0
    for attempt in range(tries):
        try:
            r = client.get(URL, params=params, timeout=90)
            r.raise_for_status()
            data = r.json()
            if "error" in data:
                raise RuntimeError(f"ArcGIS error: {data['error']}")
            return data
        except (httpx.HTTPError, RuntimeError, json.JSONDecodeError):
            if attempt == tries - 1:
                raise
            time.sleep(delay)
            delay *= 2
    raise AssertionError("unreachable")


def iter_town(client: httpx.Client, town_id: int, pause: float = 0.3) -> Iterator[dict[str, Any]]:
    for code in USE_TYPES:
        for uc in (f"{town_id}_{code}", f"{town_id}_{code}0"):
            offset = 0
            while True:
                data = _get(client, {"where": f"TOWNID_UC='{uc}'", "outFields": FIELDS, "returnGeometry": "false",
                                     "orderByFields": "OBJECTID", "resultOffset": offset,
                                     "resultRecordCount": PAGE, "f": "json"})
                feats = data.get("features", [])
                for f in feats:
                    yield f["attributes"]
                if not feats or not data.get("exceededTransferLimit", len(feats) == PAGE):
                    break
                offset += len(feats)
                time.sleep(pause)


def fetch(raw_dir: Path, towns: dict[str, int], progress: Callable[[str, int], None] | None = None) -> Path:
    """Download every configured town to data/raw/worcester/massgis/<date>.jsonl.gz (reused if present today)."""
    folder = raw_dir / "massgis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{date.today().isoformat()}.jsonl.gz"
    if path.exists():
        return path
    tmp = path.with_suffix(".part")
    with httpx.Client(headers={"User-Agent": "real-estate-research-agent/0.3"}) as client, \
            gzip.open(tmp, "wt", encoding="utf-8") as fh:
        for name, tid in towns.items():
            n = 0
            for row in iter_town(client, tid):
                fh.write(json.dumps(row) + "\n")
                n += 1
            if progress:
                progress(name, n)
    tmp.replace(path)
    return path


def _sale_date(raw: Any, today: date) -> str | None:
    s = str(raw or "").strip()
    if not re.fullmatch(r"\d{8}", s):
        return None
    try:
        d = date(int(s[:4]), int(s[4:6]), int(s[6:]))
    except ValueError:
        return None
    if d >= today or d.year < 1900:
        return None  # impossible dates exist in some towns (e.g. a future date)
    return d.isoformat()


def _zip5(z: Any) -> str | None:
    m = re.match(r"\s*(\d{5})", str(z or ""))
    return m.group(1) if m else None


def ingest(conn, path: Path, source_id: str, src: dict[str, Any], market_id: str = "worcester",
           today: date | None = None, reprocess: bool = False) -> dict[str, int]:
    """reprocess=True re-reads an already loaded file (after a mapping fix); unchanged values are no-ops."""
    today = today or date.today()
    stats = {"rows": 0, "properties": 0, "observations": 0, "sales": 0, "sales_rejected_dates": 0, "skipped": 0}
    with conn:
        store.ensure_source(conn, source_id, src)
        record_id, is_new = store.register_record(conn, source_id, store.sha256_file(path), str(path), 0, False)
        if not is_new and not reprocess:
            stats["already_loaded"] = 1
            return stats
        seen: set[str] = set()
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                stats["rows"] += 1
                code = str(r.get("USE_CODE") or "")[:3]
                if code not in USE_TYPES or not r.get("PROP_ID") or not r.get("TOWN_ID"):
                    stats["skipped"] += 1
                    continue
                parcel = f"{r['TOWN_ID']}-{str(r['PROP_ID']).strip()}"
                if parcel in seen:
                    continue
                seen.add(parcel)
                ptype, units = USE_TYPES[code]
                town = str(r.get("CITY") or "").strip().upper() or None
                site = re.sub(r"\s*#\s*$", "", str(r.get("SITE_ADDR") or "").strip()) or None
                full_site = f"{site} {town.title()} MA" if site and town else site
                pid = store.upsert_property(conn, market_id, parcel, site, address_key(site))
                stats["properties"] += 1
                mail = None
                if r.get("OWN_ADDR") and str(r["OWN_ADDR"]).strip():
                    mail = " ".join(str(x).strip() for x in (r.get("OWN_ADDR"), r.get("OWN_CITY"), r.get("OWN_STATE"),
                                                             _zip5(r.get("OWN_ZIP"))) if x and str(x).strip())
                land, bldg, other, total = (r.get(k) for k in ("LAND_VAL", "BLDG_VAL", "OTHER_VAL", "TOTAL_VAL"))
                values = {
                    "tmk_display": (parcel, "verified", None),
                    "raw_property_class": (f"{r.get('USE_CODE')} {r.get('USE_DESC') or ''}".strip(), "verified", None),
                    "property_type": (ptype, "calculated", "high"),
                    "units": (units if ptype == "multi_unit" else None, "calculated", "high"),
                    "tenure": ("fee_simple", "assumption", "medium"),
                    "assessed_land": (land, "verified", None),
                    # Town pages show "Improvements" = main building + extra features/outbuildings
                    # (owner's check 2026-12-23: every mismatch equalled OTHER_VAL). Keep all three.
                    "assessed_building": ((bldg or 0) + (other or 0) if bldg is not None else None, "calculated", "high"),
                    "assessed_building_main": (bldg, "verified", None),
                    "assessed_other": (other, "verified", None),
                    "assessed_total": (total, "verified", None),
                    "year_built": (r.get("YEAR_BUILT") or None, "verified", None),
                    "building_area_sqft": (r.get("RES_AREA") or None, "verified", None),
                    "rooms": (r.get("NUM_ROOMS") or None, "verified", None),
                    "style": (r.get("STYLE"), "verified", None),
                    "zoning": (r.get("ZONING"), "verified", None),
                    "owner_names": (json.dumps([r["OWNER1"].strip()]) if r.get("OWNER1") else None, "verified", None),
                    "owner_mailing_address": (mail, "verified", None),
                    "site_addresses": (full_site, "verified", None),
                    "address_source": ("massgis", "verified", None),
                    "region": (town, "verified", None),
                    "neighborhood": (_zip5(r.get("ZIP")) if (_zip5(r.get("ZIP")) or "").startswith(("015", "016")) else None,
                                     "verified", "low"),  # ZIP: provisional neighborhood; invalid ZIPs dropped
                }
                fy = str(r.get("FY") or "") or None
                for fld, (val, kind, conf) in values.items():
                    if val in ("", None):
                        val, kind = None, "unknown"
                    if store.observe(conn, pid, fld, val, kind, record_id, effective_date=fy, confidence=conf):
                        stats["observations"] += 1
                price = r.get("LS_PRICE")
                if r.get("LS_DATE"):
                    sd = _sale_date(r.get("LS_DATE"), today)
                    if sd is None:
                        stats["sales_rejected_dates"] += 1
                    elif price is not None:
                        flag, reason = (0, "nominal price (under $1,000)") if float(price) < 1000 else \
                            (None, "latest recorded sale; no arm's-length code in source")
                        deed = f"Book {r.get('LS_BOOK')} Page {r.get('LS_PAGE')}" if r.get("LS_BOOK") else None
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO transactions (property_id, sale_date, price, deed_ref, arms_length, "
                            "arms_length_reason, record_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (pid, sd, float(price), deed, flag, reason, record_id))
                        stats["sales"] += cur.rowcount
        conn.execute("UPDATE source_records SET row_count=? WHERE record_id=?", (stats["rows"], record_id))
    return stats
