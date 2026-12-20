"""Fetch City and County of Honolulu cadastral tables from the official
ArcGIS REST service behind Honolulu open data, then build the two normalized
CSVs that the HOLIS ingesters read.

Verified on 2026-12-20 (data spike):
  ASMTGIS    (layer 9)  one row per parcel: parid (12-digit TMK), taxyr, landvalue, buildingvalue
  OWNDAT     (layer 6)  tax-bill owner, mailing address, site address parts (addrnum, addrstreet, ...)
  OWNERTYPE  (layer 7)  every owner row with owntype_desc ('Fee Owner', 'Lessee', ...)
  SEPARATIONS(layer 14) 8-digit tmk + zoning (zoning attribute last valued 2009, so treated as medium confidence)
  Address Points (Cadastral_2020 layer 3) site addresses by 8-digit tmk (building address, no condo unit)
Note: OWNDAT's addrnum/addrstreet fields are the owner's structured MAILING address, not the site.
No sales prices or dates exist in these tables; sales stay a manual import.
Terms: the portal carries a disclaimer only (no named license, accuracy not guaranteed).
"""
from __future__ import annotations

import csv
import gzip
import json
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/CadastralTables/FeatureServer"
PAGE = 2000

ADDR_BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/Cadastral_2020/FeatureServer"

TABLES: dict[str, dict[str, Any]] = {
    "addresspoints": {"base": ADDR_BASE, "layer": 3, "fields": "address_id,tmk,full_number,streetname,city,zip"},
    "asmtgis": {"layer": 9, "fields": "parid,taxyr,landvalue,buildingvalue"},
    "owndat": {"layer": 6, "fields": "parid,taxbillowner,owntype1,taxbilladdress,taxbillcity,taxbillstate,"
                                      "taxbillzip5,addrnum,addrdir,addrstreet,addrtype,addrunit"},
    "ownertype": {"layer": 7, "fields": "parid,owntype_desc,taxbillown1"},
    "separations": {"layer": 14, "fields": "tmk,sepnum,zone"},
}


def _get(client: httpx.Client, url: str, params: dict[str, Any], tries: int = 4) -> dict[str, Any]:
    delay = 2.0
    for attempt in range(tries):
        try:
            r = client.get(url, params=params, timeout=60)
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


def iter_rows(name: str, client: httpx.Client | None = None, pause: float = 0.2) -> Iterator[dict[str, Any]]:
    spec = TABLES[name]
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": "real-estate-research-agent/0.2"})
    try:
        offset = 0
        while True:
            data = _get(client, f"{spec.get('base', BASE)}/{spec['layer']}/query", {
                "where": "1=1", "outFields": spec["fields"], "returnGeometry": "false",
                "orderByFields": "objectid", "resultOffset": offset, "resultRecordCount": PAGE, "f": "json"})
            feats = data.get("features", [])
            for f in feats:
                yield f["attributes"]
            if not feats or not data.get("exceededTransferLimit", len(feats) == PAGE):
                break
            offset += len(feats)
            time.sleep(pause)
    finally:
        if own:
            client.close()


def fetch_all(raw_dir: Path, progress: Callable[[str, int], None] | None = None) -> dict[str, Path]:
    """Download each table to data/raw/oahu/<table>/<date>.jsonl.gz (kept for reproducibility).
    A table already downloaded today is reused, so an interrupted run resumes where it stopped."""
    out = {}
    stamp = date.today().isoformat()
    for name in TABLES:
        folder = raw_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stamp}.jsonl.gz"
        if path.exists():
            out[name] = path
            continue
        n = 0
        tmp = path.with_suffix(".part")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            for row in iter_rows(name):
                fh.write(json.dumps(row) + "\n")
                n += 1
                if progress and n % 50000 == 0:
                    progress(name, n)
        tmp.replace(path)  # only complete downloads get the final name
        if progress:
            progress(name, n)
        out[name] = path
    return out


def _read(path: Path) -> Iterator[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)


def _join(*parts: Any) -> str | None:
    s = " ".join(str(p).strip() for p in parts if p not in (None, "") and str(p).strip())
    return s or None


def build_normalized(files: dict[str, Path], out_dir: Path) -> dict[str, Path]:
    """Write assessment.csv and owners.csv in the column layout the HOLIS ingesters expect."""
    out_dir.mkdir(parents=True, exist_ok=True)
    zoning: dict[str, str] = {}
    for r in _read(files["separations"]):
        if r.get("tmk") and r.get("zone") and (r.get("sepnum") in ("000", None) or r["tmk"] not in zoning):
            zoning[r["tmk"]] = r["zone"]
    kinds: dict[str, set[str]] = {}
    names: dict[str, list[str]] = {}
    for r in _read(files["ownertype"]):
        pid = r.get("parid")
        if not pid:
            continue
        if r.get("owntype_desc"):
            kinds.setdefault(pid, set()).add(r["owntype_desc"])
        nm = (r.get("taxbillown1") or "").strip()
        if nm and nm not in names.setdefault(pid, []):
            names[pid].append(nm)
    points: dict[str, list[tuple[int, str]]] = {}
    for r in _read(files["addresspoints"]):
        tmk, num, street = r.get("tmk"), r.get("full_number"), r.get("streetname")
        if not (tmk and num and street):
            continue
        points.setdefault(tmk, []).append((r.get("address_id") or 0, f"{str(num).strip()} {str(street).strip()}"))
    sites: dict[str, list[str]] = {}
    for tmk, lst in points.items():
        seen: list[str] = []
        for _, a in sorted(lst):
            if a not in seen:
                seen.append(a)
        sites[tmk] = seen
    owners: dict[str, dict[str, Any]] = {}
    for r in _read(files["owndat"]):
        pid = r.get("parid")
        if pid and pid not in owners:
            owners[pid] = r

    def tenure(pid: str) -> str:
        k = kinds.get(pid, set())
        if any("Lessee" in x or "Lease" in x for x in k):
            return "LEASEHOLD"
        if k & {"Fee Owner", "Owner", "Owner/Multiclaimant"}:
            return "FEE"
        return ""

    a_path, o_path = out_dir / "assessment.csv", out_dir / "owners.csv"
    with open(a_path, "w", newline="", encoding="utf-8") as fa:
        w = csv.writer(fa)
        w.writerow(["TMK", "CLASS", "LANDVALUE", "BLDGVALUE", "SITEADDRESS", "PROJECTADDRESS", "SITEADDRESSES",
                    "TENURE", "TAXYR"])
        for r in _read(files["asmtgis"]):
            pid = r.get("parid")
            if not pid:
                continue
            addrs = sites.get(pid[:8], [])
            cpr = pid[8:] not in ("", "0000")
            # A CPR/condo unit shares its lot's address points; which one is this unit's is not
            # in the open data (checked against the City's parcel pages), so it gets no site address.
            site = "" if cpr else (addrs[0] if addrs else "")
            project = (addrs[0] if addrs else "") if cpr else ""
            w.writerow([pid, zoning.get(pid[:8], ""), r.get("landvalue"), r.get("buildingvalue"),
                        site, project, " | ".join(addrs[:500]), tenure(pid), r.get("taxyr")])
    with open(o_path, "w", newline="", encoding="utf-8") as fo:
        w = csv.writer(fo)
        w.writerow(["TMK", "OWNER", "OWNTYPE", "MAILADDR"])
        for pid, o in owners.items():
            street = o.get("taxbilladdress") or _join(o.get("addrnum"), o.get("addrdir"), o.get("addrstreet"), o.get("addrtype"))
            if street and not o.get("taxbilladdress") and o.get("addrunit"):
                street = f"{street} #{str(o['addrunit']).strip()}"
            if street and not any(ch.isdigit() for ch in str(street)):
                street = None  # e.g. 'CONDO MASTER' is a label, not an address
            mail = _join(street, o.get("taxbillcity"), o.get("taxbillstate"), o.get("taxbillzip5")) if street else None
            owner = " / ".join(names.get(pid, [])) or o.get("taxbillowner") or ""
            w.writerow([pid, owner, "; ".join(sorted(kinds.get(pid, set()))), mail or ""])
    return {"assessment": a_path, "owners": o_path}
