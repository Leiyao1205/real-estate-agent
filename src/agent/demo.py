"""Synthetic demonstration data. Every row is fake and is stored with
is_demo = 1; reports print a DEMO banner when any demo data is present.
TMKs use zone 9 plat 999 so they cannot collide with real Oahu parcels in
practice, and addresses use the obviously fictional 'Demo' street names."""
from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

STREETS = ["Demo Pl", "Sample St", "Example Ave", "Fictional Lp", "Testing Way"]
CLASSES = ["Residential", "Residential", "Residential", "Residential A", "Commercial", "Agricultural"]


def write_demo_files(folder: Path, n: int = 60, seed: int = 7) -> dict[str, Path]:
    rng = random.Random(seed)
    folder.mkdir(parents=True, exist_ok=True)
    assess, owners, sales, listings = (folder / f for f in
                                       ("demo_assessment.csv", "demo_owners.csv", "demo_sales.csv", "demo_listings.csv"))
    rows_a, rows_o, rows_s, rows_l = [], [], [], []
    for i in range(n):
        parcel = f"{i + 1:03d}"
        cpr = "0000" if i % 5 else f"{rng.randint(1, 40):04d}"
        tmk = f"9{rng.randint(1, 9)}999{parcel}{cpr}"
        addr = f"{100 + i * 7} {rng.choice(STREETS)}" + (f" #{int(cpr)}" if cpr != "0000" else "")
        land = rng.randint(250, 1100) * 1000
        bldg = rng.randint(20, 600) * 1000
        rows_a.append({"TMK": tmk, "CLASS": rng.choice(CLASSES), "LANDVALUE": land, "BLDGVALUE": bldg,
                       "SITEADDRESS": addr, "TENURE": rng.choice(["FEE", "FEE", "FEE", "LEASEHOLD", ""]),
                       "YRBLT": rng.randint(1940, 2015), "LIVAREA": rng.randint(600, 2600)})
        absentee = rng.random() < 0.35
        rows_o.append({"TMK": tmk, "OWNER": f"DEMO OWNER {i + 1}", "OWNTYPE": rng.choice(["Fee Owner", "Lessee"]),
                       "MAILADDR": f"PO Box {1000 + i}, Las Vegas NV" if absentee else addr})
        if rng.random() < 0.6:
            d = date.today() - timedelta(days=rng.randint(30, 365 * 30))
            price = int((land + bldg) * rng.uniform(0.3, 1.3))
            rows_s.append({"tmk": tmk, "sale_date": d.isoformat(), "price": price, "deed_ref": f"DEMO-{i}"})
        if rng.random() < 0.2:
            rows_l.append({"tmk": tmk, "address": "", "price": int((land + bldg) * rng.uniform(0.9, 1.4)),
                           "days_on_market": rng.randint(1, 200), "status": "active",
                           "url": "", "notes": "DEMO listing", "observed_on": date.today().isoformat()})
    for path, rows in ((assess, rows_a), (owners, rows_o), (sales, rows_s), (listings, rows_l)):
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    return {"assessment": assess, "owners": owners, "sales": sales, "listings": listings}
