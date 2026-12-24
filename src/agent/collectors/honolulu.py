"""Fetch City and County of Honolulu cadastral tables from the official
ArcGIS REST service behind Honolulu open data, then build the two normalized
CSVs that the HOLIS ingesters read.

Verified on 2026-12-20 (data spike):
  ASMTGIS    (layer 9)  one row per parcel: parid (12-digit TMK), taxyr, landvalue, buildingvalue
  OWNDAT     (layer 6)  tax-bill owner, mailing address, site address parts (addrnum, addrstreet, ...)
  OWNERTYPE  (layer 7)  every owner row with owntype_desc ('Fee Owner', 'Lessee', ...)
  SEPARATIONS(layer 14) 8-digit tmk + zoning (zoning attribute last valued 2009, so treated as medium confidence)
  LEGDAT     (layer 11) legal description; unitno is the unit or lot label the City appends to the
                        location address on its parcel pages ('1706', '1H2', 'LOT 17'; '0' means none)
  Address Points (Cadastral_2020 layer 3) site addresses by 8-digit tmk. A lot can have several points
                        (ohana units, multi-building condos) and nothing says which is the City's primary one.
Note: OWNDAT's addrnum/addrstreet fields are the owner's structured MAILING address, not the site.
No sales prices or dates exist in these tables; Oahu sales come from the City sales file (collectors/city_sales.py).
Terms: the portal carries a disclaimer only (no named license, accuracy not guaranteed).
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from agent.normalize.address import match_score

BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/CadastralTables/FeatureServer"
PAGE = 2000

PRI_BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/PropertyReportInfo/FeatureServer"
REALTOR_BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/Realtor_Neighborhoods_2012/FeatureServer"
ADDR_BASE = "https://services.arcgis.com/tNJpAOha4mODLkXz/arcgis/rest/services/Cadastral_2020/FeatureServer"

TABLES: dict[str, dict[str, Any]] = {
    "addresspoints": {"base": ADDR_BASE, "layer": 3, "fields": "address_id,tmk,full_number,streetname,city,zip",
                      "geometry": True},
    # Honolulu Board of Realtors neighborhood polygons published by the City (DPP/HOLIS), last updated 2012.
    # Used to place each parcel in a region and neighborhood for submarket analysis.
    # City location address per parcel (incl. condo unit), as shown on the City's parcel pages.
    # Tax year 2024 snapshot; spot-checked against 9 official pages on 2026-12-23, all matched.
    "location_addresses": {"base": PRI_BASE, "layer": 1, "fields": "parid,taxyr,merged_address"},
    "realtor_areas": {"base": REALTOR_BASE, "layer": 0, "fields": "region,neighborho", "geometry": True},
    "asmtgis": {"layer": 9, "fields": "parid,taxyr,landvalue,buildingvalue"},
    "owndat": {"layer": 6, "fields": "parid,taxbillowner,owntype1,taxbilladdress,taxbillcity,taxbillstate,"
                                      "taxbillzip5,addrnum,addrdir,addrstreet,addrtype,addrunit"},
    "ownertype": {"layer": 7, "fields": "parid,owntype_desc,taxbillown1"},
    "separations": {"layer": 14, "fields": "tmk,sepnum,zone"},
    "legdat": {"layer": 11, "fields": "parid,unitno"},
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
                "where": "1=1", "outFields": spec["fields"],
                "returnGeometry": "true" if spec.get("geometry") else "false", "outSR": 4326,
                "orderByFields": "objectid", "resultOffset": offset, "resultRecordCount": PAGE, "f": "json"})
            feats = data.get("features", [])
            for f in feats:
                row = dict(f["attributes"])
                g = f.get("geometry")
                if spec.get("geometry") and g:
                    if "x" in g:
                        row["_x"], row["_y"] = g["x"], g["y"]
                    elif "rings" in g:
                        row["_rings"] = g["rings"]
                yield row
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


def display_number(full_number: Any) -> str:
    """'94-0389' -> '94-389', the way the City writes it on parcel pages. '61B' and '1234' unchanged."""
    text = str(full_number).strip()
    m = re.fullmatch(r"(\d+)-0*(\d+.*)", text)
    return f"{m.group(1)}-{m.group(2)}" if m else text


def unit_label(unitno: Any) -> str:
    u = str(unitno or "").strip()
    if u in ("", "0"):
        return ""
    return u if re.match(r"[A-Za-z]+\s", u) else f"APT {u}"  # 'LOT 17' stays, '1706' -> 'APT 1706'


def _street_of(mail: str | None) -> str | None:
    """Street part of a tax-bill mailing address (drops a trailing unit)."""
    if not mail:
        return None
    return re.split(r"\s+(?:APT|UNIT|STE|SUITE|#)\s*", mail, maxsplit=1)[0]


def _unit_in(mail: str | None, unitno: str) -> bool:
    if not mail or not unitno:
        return False
    return re.search(rf"(?:APT|UNIT|STE|SUITE|#)\s*{re.escape(unitno)}\b", mail.upper()) is not None


def choose_address(points: list[str], unitno: str, cpr: bool, mail: str | None) -> tuple[str, str]:
    """Return (site_address, ambiguous_note). Exactly one of them is non-empty unless there are no points.
    The City's primary address for a lot with several points is not in the open data, so we only pick one
    when the evidence is unambiguous; otherwise we show the candidates and say so."""
    if not points:
        return "", ""
    label = unit_label(unitno)
    chosen = None
    if len(points) == 1:
        chosen = points[0]
    else:
        street = _street_of(mail)
        hits = [p for p in points if street and match_score(street, p) >= 92]
        if len(hits) == 1 and (not cpr or _unit_in(mail, unitno)):
            chosen = hits[0]  # owner gets the tax bill at one of the lot's addresses (and same unit)
        elif not cpr:
            plain = [p for p in points if not re.match(r"\S*\d[A-Za-z]\s", p)]
            nums = {re.sub(r"[A-Za-z]$", "", p.split(" ", 1)[0]) for p in points}
            if len(plain) == 1 and len(nums) == 1:
                chosen = plain[0]  # '61 MIKIMIKI PL' over '61B MIKIMIKI PL'
    if chosen:
        return (f"{chosen} {label}" if label else chosen), ""
    shown = " or ".join(points[:3]) + (f" (and {len(points) - 3} more)" if len(points) > 3 else "")
    prefix = f"{label} in a building at " if label else ""
    return "", f"{prefix}{shown}"


def _area_lookup(files: dict[str, Path], points_xy: dict[str, tuple[float, float]]) -> dict[str, tuple[str, str]]:
    """Map each 8-digit tmk to (region, neighborhood) by locating its first address point in the
    Realtor neighborhood polygons. Lots without an address point stay unassigned."""
    if not files.get("realtor_areas") or not points_xy:
        return {}
    from shapely import STRtree, points as mkpoints
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    polys, labels = [], []
    for r in _read(files["realtor_areas"]):
        rings = r.get("_rings")
        if not rings:
            continue
        shape = unary_union([Polygon(ring).buffer(0) for ring in rings if len(ring) >= 4])
        polys.append(shape)
        labels.append(((r.get("region") or "").strip(), (r.get("neighborho") or "").strip()))
    tree = STRtree(polys)
    tmks = list(points_xy)
    pts = mkpoints([points_xy[t] for t in tmks])
    idx_pt, idx_poly = tree.query(pts, predicate="within")
    out: dict[str, tuple[str, str]] = {}
    for i, j in zip(idx_pt, idx_poly):
        out.setdefault(tmks[i], labels[j])
    return out


def build_normalized(files: dict[str, Path], out_dir: Path) -> dict[str, Path]:
    """Write assessment.csv and owners.csv in the column layout the HOLIS ingesters expect."""
    out_dir.mkdir(parents=True, exist_ok=True)
    zoning: dict[str, str] = {}
    for r in _read(files["separations"]):
        if r.get("tmk") and r.get("zone") and (r.get("sepnum") in ("000", None) or r["tmk"] not in zoning):
            zoning[r["tmk"]] = r["zone"]
    units: dict[str, str] = {}
    if files.get("legdat"):
        for r in _read(files["legdat"]):
            if r.get("parid") and r["parid"] not in units:
                units[r["parid"]] = str(r.get("unitno") or "").strip()
    kinds: dict[str, set[str]] = {}
    named: dict[str, list[tuple[str, str]]] = {}
    for r in _read(files["ownertype"]):
        pid = r.get("parid")
        if not pid:
            continue
        if r.get("owntype_desc"):
            kinds.setdefault(pid, set()).add(r["owntype_desc"])
        nm = (r.get("taxbillown1") or "").strip()
        if nm and nm not in [n for n, _ in named.setdefault(pid, [])]:
            named[pid].append((nm, r.get("owntype_desc") or ""))
    names: dict[str, list[str]] = {}
    for pid, lst in named.items():
        with_role = {re.sub(r"\s+(TR|TRS|TRUST|TRUSTEE)$", "", n) for n, role in lst if role}
        # A name with no role that repeats a listed owner minus 'TR' (same person as trustee) is not
        # shown on the City's page as a second owner, so we drop it too.
        names[pid] = [n for n, role in lst if role or n not in with_role]
    points: dict[str, list[tuple[int, str]]] = {}
    first_xy: dict[str, tuple[int, tuple[float, float]]] = {}
    for r in _read(files["addresspoints"]):
        tmk, num, street = r.get("tmk"), r.get("full_number"), r.get("streetname")
        if not (tmk and num and street):
            continue
        points.setdefault(tmk, []).append((r.get("address_id") or 0, f"{display_number(num)} {str(street).strip()}"))
        if r.get("_x") is not None and (tmk not in first_xy or (r.get("address_id") or 0) < first_xy[tmk][0]):
            first_xy[tmk] = (r.get("address_id") or 0, (r["_x"], r["_y"]))
    sites: dict[str, list[str]] = {}
    for tmk, lst in points.items():
        seen: list[str] = []
        for _, a in sorted(lst):
            if a not in seen:
                seen.append(a)
        sites[tmk] = seen
    areas = _area_lookup(files, {t: v[1] for t, v in first_xy.items()})
    locations: dict[str, str] = {}
    if files.get("location_addresses"):
        for r in _read(files["location_addresses"]):
            addr = re.sub(r"\s+", " ", str(r.get("merged_address") or "")).strip()
            if r.get("parid") and addr and any(ch.isdigit() for ch in addr):
                locations.setdefault(r["parid"], addr)
    owners: dict[str, dict[str, Any]] = {}
    for r in _read(files["owndat"]):
        pid = r.get("parid")
        if pid and pid not in owners:
            owners[pid] = r

    def mailing(o: dict[str, Any]) -> str | None:
        street = o.get("taxbilladdress") or _join(o.get("addrnum"), o.get("addrdir"), o.get("addrstreet"), o.get("addrtype"))
        if street and not o.get("taxbilladdress") and o.get("addrunit"):
            street = f"{street} #{str(o['addrunit']).strip()}"
        if street and not any(ch.isdigit() for ch in str(street)):
            return None  # e.g. 'CONDO MASTER' is a label, not an address
        return _join(street, o.get("taxbillcity"), o.get("taxbillstate"), o.get("taxbillzip5")) if street else None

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
                    "UNITNO", "TENURE", "TAXYR", "REGION", "NEIGHBORHOOD", "ADDRESSSOURCE"])
        for r in _read(files["asmtgis"]):
            pid = r.get("parid")
            if not pid:
                continue
            addrs = sites.get(pid[:8], [])
            cpr = pid[8:] not in ("", "0000")
            unitno = units.get(pid, "")
            o = owners.get(pid)
            official = locations.get(pid)
            if official:
                site, note, asrc = official, "", "city_location_address"
            else:
                site, note = choose_address(addrs, unitno if unitno != "0" else "", cpr, mailing(o) if o else None)
                asrc = "address_points" if site else ("ambiguous" if note else "")
            w.writerow([pid, zoning.get(pid[:8], ""), r.get("landvalue"), r.get("buildingvalue"),
                        site, note, " | ".join(addrs[:500]), "" if unitno == "0" else unitno, tenure(pid), r.get("taxyr"),
                        *areas.get(pid[:8], ("", "")), asrc])
    with open(o_path, "w", newline="", encoding="utf-8") as fo:
        w = csv.writer(fo)
        w.writerow(["TMK", "OWNER", "OWNTYPE", "MAILADDR"])
        for pid, o in owners.items():
            owner = " / ".join(names.get(pid, [])) or o.get("taxbillowner") or ""
            w.writerow([pid, owner, "; ".join(sorted(kinds.get(pid, set()))), mailing(o) or ""])
    return {"assessment": a_path, "owners": o_path}
