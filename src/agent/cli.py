"""Command-line interface. Every command checks the kill switch first."""
from __future__ import annotations

import traceback
from pathlib import Path

import typer

from . import decisions as dec
from .collectors import holis, honolulu
from .config import Config, KillSwitchEngaged
from .db import store
from .db.connection import backup, connect, migrate
from .demo import write_demo_files
from .discovery.screens import run_screens
from .scoring import run_scores
from .imports import manual
from .reporting.build import build
from . import quality as q
from datetime import date

MARKET_OPT = typer.Option(None, "--market", help="oahu or worcester (default from settings.yaml)")

app = typer.Typer(add_completion=False, help="Research-only wholesaling research agent (Oahu first).")


def _open(market_id: str | None = None):
    cfg = Config()
    try:
        cfg.check_kill_switch()
    except KillSwitchEngaged as exc:
        typer.secho(f"Halted: {exc}", fg="red")
        raise typer.Exit(2)
    conn = connect(cfg.db_path)
    migrate(conn)
    market = cfg.market(market_id or cfg.settings.get("default_market", "oahu"))
    with conn:
        store.ensure_market(conn, market)
        for sid, src in cfg.sources.items():
            store.ensure_source(conn, sid, src)
    return cfg, conn, market


@app.command()
def init():
    """Create the database and apply migrations."""
    cfg, conn, market = _open()
    typer.echo(f"Database ready at {cfg.db_path} (market: {market['name']}).")


@app.command("ingest-assessment")
def ingest_assessment(file: Path, source: str = "holis_assessment"):
    """Load a HOLIS assessment CSV you downloaded. Source must be approved in config/sources.yaml."""
    cfg, conn, market = _open()
    src = cfg.require_approved(source)
    st = holis.ingest_assessment(conn, file, source, src, market["market_id"])
    _report_ingest(st)


@app.command("ingest-owners")
def ingest_owners(file: Path, source: str = "holis_owners"):
    """Load a HOLIS owner CSV you downloaded. Source must be approved in config/sources.yaml."""
    cfg, conn, market = _open()
    src = cfg.require_approved(source)
    st = holis.ingest_owners(conn, file, source, src, market["market_id"])
    _report_ingest(st)


def _report_ingest(st):
    if st.already_loaded:
        typer.echo("This exact file was already loaded; nothing changed.")
        return
    typer.echo(f"Rows {st.rows}, properties {st.properties_touched}, new observations {st.observations_written}, "
               f"rejected {len(st.rejected)}")
    for line, why in st.rejected[:10]:
        typer.echo(f"  line {line}: {why}")


@app.command("fetch-worcester")
def fetch_worcester(skip_download: bool = typer.Option(False, help="Rebuild from the latest raw file only"),
                    reprocess: bool = typer.Option(False, help="Re-read an already loaded file after a mapping fix")):
    """Download Worcester and surrounding-town parcels from MassGIS (free, official API) and ingest them."""
    from .collectors import massgis
    cfg, conn, market = _open("worcester")
    src = cfg.require_approved("massgis_parcels")
    raw = cfg.root / "data" / "raw" / "worcester"
    job = store.start_job(conn, "fetch_worcester")
    try:
        if skip_download:
            path = sorted((raw / "massgis").glob("*.jsonl.gz"))[-1]
        else:
            path = massgis.fetch(raw, market["towns"], lambda n, k: typer.echo(f"  {n}: {k:,} parcels"))
        st = massgis.ingest(conn, path, "massgis_parcels", src, market["market_id"], reprocess=reprocess)
    except Exception:
        store.finish_job(conn, job, "failed", traceback.format_exc())
        typer.secho("Worcester fetch failed; see the jobs table.", fg="red")
        raise typer.Exit(1)
    store.finish_job(conn, job, "succeeded")
    typer.echo(", ".join(f"{k} {v:,}" for k, v in st.items()))


@app.command("import-city-sales")
def import_city_sales(path: Path = typer.Argument(..., help="Sales.txt from the City's records request"),
                      reclassify: bool = typer.Option(False, help="Re-apply the validity code table to loaded sales")):
    """Load the City's Oahu sales history (sale dates, prices, deed type, City validity code)."""
    from .collectors import city_sales
    cfg, conn, market = _open("oahu")
    src = cfg.require_approved("city_sales_oahu")
    job = store.start_job(conn, "import_city_sales")
    try:
        st = city_sales.ingest(conn, path, "city_sales_oahu", src, market["market_id"])
        if reclassify:
            st.update(city_sales.reclassify(conn))
    except Exception:
        store.finish_job(conn, job, "failed", traceback.format_exc())
        typer.secho("City sales import failed; see the jobs table.", fg="red")
        raise typer.Exit(1)
    store.finish_job(conn, job, "succeeded")
    typer.echo(", ".join(f"{k} {v:,}" for k, v in st.items()))


def _rentcast(cfg, conn, job_id=None):
    from .providers import rentcast as rc
    rcfg = cfg.budgets["rentcast"]

    def allowed():
        cfg.check_kill_switch()
        cfg.require_approved("rentcast")
    gate = rc.UsageGate(conn, rcfg, job_id=job_id)
    import os
    auth = os.environ.get("RENTCAST_AUTH") or rcfg.get("auth", "keyring")  # cloud sessions run with RENTCAST_AUTH=proxy
    return rc.RentCastClient(conn, gate, cfg.root / "data" / "raw" / "rentcast", auth, allowed), gate


@app.command("rentcast-set-key")
def rentcast_set_key():
    """Store the RentCast API key in this computer's credential store (Windows Credential Manager).
    The key is typed into a hidden prompt; it is never shown, logged or saved in the project."""
    import getpass

    import keyring
    from .providers.rentcast import KEYRING_SERVICE, KEYRING_USER
    key = getpass.getpass("RentCast API key (input hidden): ").strip()
    if not key:
        typer.secho("No key entered; nothing saved.", fg="yellow")
        raise typer.Exit(1)
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)
    typer.echo("Saved to the system credential store.")


@app.command("rentcast-usage")
def rentcast_usage():
    """Show RentCast requests used in the last 31 days against the hard limit."""
    cfg, conn, _ = _open()
    _, gate = _rentcast(cfg, conn)
    typer.echo(f"RentCast: {gate.used()} of {gate.limit} requests used in the last 31 days; {gate.remaining()} left. "
               f"Per-run limit {gate.per_run}. Paid overage allowed: {gate.allow_overage}.")


@app.command("rentcast-listings")
def rentcast_listings(market_id: str = MARKET_OPT,
                      city: str = typer.Option(..., help="City as RentCast spells it, e.g. Honolulu"),
                      state: str = typer.Option("HI"),
                      pages: int = typer.Option(1, help="Requests to spend (500 listings each). Each one counts."),
                      status: str = typer.Option("Active"),
                      property_type: str = typer.Option(None, help="RentCast types joined with |, e.g. 'Single Family|Multi-Family'")):
    """Fetch sale listings from RentCast (counts against the hard limit) and match them to parcels."""
    import csv as _csv

    from .providers.rentcast import MissingKey, UsageLimitReached
    cfg, conn, market = _open(market_id)
    job = store.start_job(conn, "rentcast_listings")
    client, gate = _rentcast(cfg, conn, job)
    typer.echo(f"Before: {gate.remaining()} RentCast requests left in the 31-day window.")
    rows, total = [], None
    try:
        for page in range(pages):
            body, headers, cached = client.sale_listings(city, state, status=status, offset=page * 500,
                                                         property_type=property_type)
            total = headers.get("x-total-count") or headers.get("X-Total-Count") or total
            items = body if isinstance(body, list) else body.get("data", [])
            typer.echo(f"  page {page + 1}: {len(items)} listings{' (saved copy, no request used)' if cached else ''}")
            for it in items:
                addr = " ".join(x for x in (it.get("addressLine1"), it.get("addressLine2")) if x)
                rows.append({"tmk": "", "address": addr or it.get("formattedAddress") or "", "price": it.get("price"),
                             "days_on_market": it.get("daysOnMarket"), "status": it.get("status"),
                             "url": "", "notes": f"RentCast id {it.get('id')}; MLS {it.get('mlsNumber') or 'n/a'}; "
                                                 f"listed {str(it.get('listedDate') or '')[:10]}; type {it.get('propertyType')}"})
            if len(items) >= 500:
                typer.secho("  500 returned: this area may have more listings than one request covers.", fg="yellow")
            if len(items) < 500:
                break
    except (UsageLimitReached, MissingKey) as exc:
        store.finish_job(conn, job, "failed", str(exc))
        typer.secho(str(exc), fg="red")
        raise typer.Exit(1)
    tag = (city + ("_" + property_type if property_type else "")).lower().replace(" ", "-").replace("|", "+")
    out = cfg.root / "data" / "processed" / market["market_id"] / f"rentcast_listings_{date.today().isoformat()}_{tag}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = _csv.DictWriter(fh, fieldnames=["tmk", "address", "price", "days_on_market", "status", "url", "notes"])
        w.writeheader()
        w.writerows([r for r in rows if r["price"]])
    st = manual.import_listings(conn, out, market["market_id"], source_id="rentcast")
    store.finish_job(conn, job, "succeeded")
    typer.echo(f"Listings: {len(rows)} received (RentCast total {total or 'unknown'}); matched {st.imported}, "
               f"unmatched {len(st.unmatched)}, invalid {len(st.invalid)}, already had {st.duplicates}.")
    typer.echo(f"After: {gate.remaining()} RentCast requests left.")


@app.command("fetch-oahu")
def fetch_oahu(skip_download: bool = typer.Option(False, help="Rebuild from the latest raw files only")):
    """Download Honolulu assessment and owner tables (free, official API), normalize and ingest them."""
    cfg, conn, market = _open()
    a_src = cfg.require_approved("holis_assessment")
    o_src = cfg.require_approved("holis_owners")
    raw = cfg.root / "data" / "raw" / "oahu"
    job = store.start_job(conn, "fetch_oahu")
    try:
        if skip_download:
            files = {n: sorted((raw / n).glob("*.jsonl.gz"))[-1] for n in honolulu.TABLES}
        else:
            files = honolulu.fetch_all(raw, lambda n, k: typer.echo(f"  {n}: {k:,} rows"))
        norm = honolulu.build_normalized(files, cfg.root / "data" / "processed" / "oahu")
        _report_ingest(holis.ingest_assessment(conn, norm["assessment"], "holis_assessment", a_src, market["market_id"]))
        _report_ingest(holis.ingest_owners(conn, norm["owners"], "holis_owners", o_src, market["market_id"]))
    except Exception:
        store.finish_job(conn, job, "failed", traceback.format_exc())
        typer.secho("Fetch failed; existing data was kept. See the jobs table for the error report.", fg="red")
        raise typer.Exit(1)
    store.finish_job(conn, job, "succeeded")


@app.command("import")
def import_cmd(kind: str = typer.Argument(..., help="listings or sales"), file: Path = typer.Argument(...)):
    """Import a CSV of listings or sales you collected by hand."""
    cfg, conn, market = _open()
    fn = {"listings": manual.import_listings, "sales": manual.import_sales}.get(kind)
    if fn is None:
        raise typer.BadParameter("kind must be 'listings' or 'sales'")
    st = fn(conn, file, market["market_id"])
    typer.echo(f"Imported {st.imported}, duplicates {st.duplicates}, unmatched {len(st.unmatched)}, invalid {len(st.invalid)}")
    for line, why in (st.unmatched + st.invalid)[:15]:
        typer.echo(f"  line {line}: {why}")


@app.command()
def screen(market_id: str = MARKET_OPT):
    """Run the deterministic screens and both scores over every property in the market."""
    cfg, conn, market = _open(market_id)
    job = store.start_job(conn, "screen_" + market["market_id"])
    try:
        results = run_screens(conn, job, market, market["market_id"])
        run_scores(conn, job, job, cfg.scoring(), market, cfg.deal())
    except Exception:
        store.finish_job(conn, job, "failed", traceback.format_exc())
        typer.secho("Screen failed; see the jobs table for the error report. No report was produced.", fg="red")
        raise typer.Exit(1)
    store.finish_job(conn, job, "succeeded")
    passed = sum(r.passed for r in results)
    typer.echo(f"Screened {len(results)} properties: {passed} passed, {len(results) - passed} rejected.")


@app.command()
def report(market_id: str = MARKET_OPT):
    """Build reports/<date>/<market>/daily.xlsx and daily.md from the latest screen run."""
    cfg, conn, market = _open(market_id)
    rules = market.get("submarkets") if isinstance(market.get("submarkets"), list) else []
    paths = build(conn, cfg.reports_dir, market["name"], submarket_rules=rules, market_id=market["market_id"])
    typer.echo(f"Wrote {paths.xlsx}\nWrote {paths.md}")


@app.command()
def daily(market_id: str = MARKET_OPT):
    """Screen, report, check quality and back up in one step (what the scheduler will run)."""
    screen(market_id)
    report(market_id)
    quality(sample=20, market_id=market_id)
    cfg, conn, _ = _open()
    typer.echo(f"Backup: {backup(conn, cfg.root / 'data' / 'backups')}")


@app.command()
def quality(sample: int = typer.Option(20, help="Parcels to put in the verification sample"),
            market_id: str = MARKET_OPT):
    """Write the data quality report and a verification sample with links to official parcel pages."""
    cfg, conn, market = _open(market_id)
    folder = cfg.reports_dir / date.today().isoformat() / market["market_id"]
    folder.mkdir(parents=True, exist_ok=True)
    text, _ = q.quality_report(conn, market["market_id"])
    (folder / "data_quality.md").write_text(text, encoding="utf-8")
    path = q.write_sample(conn, folder / "verification_sample.csv", sample, market_id=market["market_id"])
    typer.echo(f"Wrote {folder / 'data_quality.md'}\nWrote {path}")


@app.command("import-verification")
def import_verification(file: Path):
    """Read a filled verification_sample.csv and record match rates per field."""
    cfg, conn, _ = _open()
    n, rates = q.import_verification(conn, file)
    typer.echo(f"Recorded {n} checks.")
    for f, (m, c) in rates.items():
        typer.echo(f"  {f}: {m}/{c} matched ({m / c:.0%})")


@app.command()
def decide(property_id: int, decision: str, reason: str = typer.Option(None, "--reason")):
    """Record your decision on a property: approve, reject, investigate or watch."""
    cfg, conn, _ = _open()
    if not conn.execute("SELECT 1 FROM properties WHERE property_id=?", (property_id,)).fetchone():
        raise typer.BadParameter(f"No property with ID {property_id}")
    dec.record(conn, "property", str(property_id), decision, reason)
    typer.echo(f"Recorded {decision} for property {property_id}.")


@app.command("import-decisions")
def import_decisions(xlsx: Path):
    """Import the Decision column from a daily.xlsx you filled in."""
    cfg, conn, _ = _open()
    n, problems = dec.import_from_workbook(conn, xlsx)
    typer.echo(f"Recorded {n} decisions.")
    for p in problems:
        typer.echo(f"  {p}")


@app.command()
def demo(reset: bool = typer.Option(False, help="Delete the database first")):
    """Load clearly labeled synthetic data and produce a demo report."""
    cfg = Config()
    if reset and cfg.db_path.exists():
        cfg.db_path.unlink()
    cfg, conn, market = _open()
    files = write_demo_files(cfg.root / "data" / "raw" / "demo")
    src = cfg.sources["demo"]
    a_map = {**cfg.sources["holis_assessment"]["field_map"]}
    o_map = {**cfg.sources["holis_owners"]["field_map"]}
    holis.ingest_assessment(conn, files["assessment"], "demo", {**src, "field_map": a_map}, market["market_id"], True)
    holis.ingest_owners(conn, files["owners"], "demo", {**src, "field_map": o_map}, market["market_id"], True)
    manual.import_sales(conn, files["sales"], market["market_id"])
    manual.import_listings(conn, files["listings"], market["market_id"])
    typer.echo("Demo data loaded (all rows flagged DEMO).")
    screen()
    report()


if __name__ == "__main__":
    app()
