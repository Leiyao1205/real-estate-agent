"""Daily report: Excel workbook + Markdown summary from the latest screen run."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
DEMO_FILL = PatternFill("solid", fgColor="FCE4D6")
FLAG_FILL = PatternFill("solid", fgColor="FFF2CC")


@dataclass
class ReportPaths:
    xlsx: Path
    md: Path


def _latest_run(conn: sqlite3.Connection, market_id: str = "oahu") -> int:
    types = ("screen_" + market_id, "screen") if market_id == "oahu" else ("screen_" + market_id, "")
    row = conn.execute("SELECT job_id FROM jobs WHERE job_type IN (?, ?) AND status='succeeded' "
                       "ORDER BY job_id DESC LIMIT 1", types).fetchone()
    if not row:
        raise RuntimeError("No successful screen run yet. Run `agent screen` first.")
    return row["job_id"]


def _fact_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    props = pd.DataFrame([dict(r) for r in conn.execute(
        "SELECT property_id, parcel_id, address, is_demo FROM properties")])
    rows = pd.DataFrame([dict(r) for r in conn.execute(
        "SELECT property_id, field, value, kind, effective_date FROM current_facts")])
    if props.empty:
        return props
    if rows.empty:
        return props
    values = rows.pivot(index="property_id", columns="field", values="value")
    kinds = rows.pivot(index="property_id", columns="field", values="kind")
    kinds.columns = [f"{c}__kind" for c in kinds.columns]
    eff = rows[rows["field"] == "assessed_land"].set_index("property_id")[["effective_date"]]
    eff.columns = ["assessed_land__year"]
    return props.merge(values, left_on="property_id", right_index=True, how="left") \
                .merge(kinds, left_on="property_id", right_index=True, how="left") \
                .merge(eff, left_on="property_id", right_index=True, how="left")


def _label(value, kind) -> str:
    if value is None or (isinstance(value, float) and value != value):
        return "UNKNOWN"
    return f"{value}" if kind in (None, "verified") else f"{value} ({kind})"


QPUB = "https://qpublic.schneidercorp.com/Application.aspx?AppID=1045&PageTypeID=4&KeyValue={}"
CANDIDATE_SHEETS = {"shortlist": "Candidates", "outside_range": "Outside price range",
                    "leasehold_research": "Leasehold research"}


def _join_list(v) -> str:
    if isinstance(v, str) and v.startswith("["):
        return "; ".join(json.loads(v))
    return "" if v is None or (isinstance(v, float) and v != v) else str(v)


def _cand_table(c: pd.DataFrame) -> pd.DataFrame:
    """One row per property. Every price field has its own column and is never filled from another."""
    def g(name):
        return c[name] if name in c.columns else pd.Series([None] * len(c), index=c.index)
    num = lambda name: pd.to_numeric(g(name), errors="coerce")
    return pd.DataFrame({
        "Property ID": c["property_id"],
        "TMK": g("tmk_display").fillna(c["parcel_id"]),
        "Address": [a if isinstance(a, str) and a else (f"{pa} (exact address not in open data; check the official page)"
                    if isinstance(pa, str) and pa else "UNKNOWN") for a, pa in zip(c["address"], g("project_address"))],
        "Address confirmed": ["yes" if isinstance(a, str) and a and s != "ambiguous" else "no"
                              for a, s in zip(c["address"], g("address_source"))],
        "Submarket": g("submarket"),
        "Realtor neighborhood": g("neighborhood"),
        "Type": g("property_type"),
        "Tenure": g("tenure").fillna("UNKNOWN"),
        "Research priority (0-100)": num("research_priority"),
        "Investment score (0-100)": num("investment_score"),
        "Investment score needs": g("investment_missing").map(_join_list),
        "Assessed land ($)": num("assessed_land_value"),
        "Assessed improvements ($)": num("assessed_improvement_value"),
        "of which extra features/outbuildings ($)": num("assessed_other"),
        "Total assessed ($)": num("total_assessed_value"),
        "Assessment tax year": g("assessment_tax_year"),
        "Last sale price ($)": num("last_sale_price"),
        "Last sale date": g("last_sale_date"),
        "Last sale arm's-length check": g("last_sale_arms_length"),
        "Current asking price ($)": num("current_asking_price"),
        "Listing status": g("listing_status"),
        "Estimated as-is value ($)": num("estimated_as_is_value"),
        "Estimated ARV ($)": num("estimated_arv"),
        "Estimated renovation cost ($)": num("estimated_renovation_cost"),
        "Maximum allowable offer ($)": num("maximum_allowable_offer"),
        "Negotiated purchase price ($)": num("negotiated_purchase_price"),
        "Price check": g("range_status").map(lambda v: v.replace("_", " ") if isinstance(v, str) else "no price range applies"),
        "Notes": g("notes").map(_join_list),
        "Owner(s)": g("owner_names").map(_join_list),
        "Official parcel page": c["parcel_id"].map(lambda p: QPUB.format(p) if str(p).isdigit() and len(str(p)) == 12
                                                   else "town assessor's online database (search by address)"),
        "Signals": g("signals").map(_join_list),
        "Missing information": g("missing").map(_join_list),
        "Data": c["is_demo"].map(lambda d: "DEMO (not real)" if int(d) else "live"),
        "Decision": "",
        "Decision reason": "",
    })


def build(conn: sqlite3.Connection, out_dir: Path, market_name: str, top_n: int = 25,
          excel_rows: int = 500, submarket_rules: list | None = None, market_id: str = "oahu") -> ReportPaths:
    from ..scoring import submarket_of
    run_id = _latest_run(conn, market_id)
    today = date.today().isoformat()
    folder = out_dir / today / market_id
    folder.mkdir(parents=True, exist_ok=True)

    sr = pd.DataFrame([dict(r) for r in conn.execute("SELECT * FROM screen_results WHERE run_id=?", (run_id,))])
    facts = _fact_frame(conn)
    demo_present = bool(facts["is_demo"].astype(int).any()) if not facts.empty else False
    merged = sr.merge(facts, on="property_id", how="left")
    scores = pd.DataFrame([dict(r) for r in conn.execute(
        "SELECT property_id, research_priority, research_components, investment_score, investment_missing "
        "FROM scores WHERE run_id=?", (run_id,))])
    if not scores.empty:
        merged = merged.merge(scores, on="property_id", how="left")
    prices = pd.DataFrame([dict(r) for r in conn.execute("SELECT * FROM property_price_fields")]).drop(columns=["parcel_id"], errors="ignore")
    if not prices.empty:
        merged = merged.merge(prices, on="property_id", how="left")
    reg = merged["region"] if "region" in merged.columns else pd.Series([None] * len(merged))
    hood = merged["neighborhood"] if "neighborhood" in merged.columns else pd.Series([None] * len(merged))
    merged["submarket"] = [submarket_of((r if isinstance(r, str) else None, h if isinstance(h, str) else None),
                                        submarket_rules or []) for r, h in zip(reg, hood)]

    def col(name):
        return merged[name] if name in merged.columns else pd.Series([None] * len(merged), index=merged.index)

    if "category" not in merged.columns or merged["category"].isna().all():
        merged["category"] = merged["passed"].map({1: "shortlist", 0: "rejected"})
    if "research_priority" not in merged.columns:
        merged["research_priority"] = None
    passed = merged[merged["passed"] == 1].copy()
    passed["_rp"] = pd.to_numeric(passed["research_priority"], errors="coerce").fillna(-1)
    # A lead needs a confirmed address: parcels without one sort after every addressed parcel.
    src_col = passed["address_source"] if "address_source" in passed.columns else pd.Series([None] * len(passed), index=passed.index)
    passed["_addr"] = (passed["address"].notna() & (src_col != "ambiguous")).astype(int)
    passed = passed.sort_values(["_addr", "_rp", "signal_count", "property_id"], ascending=[False, False, False, True])
    n_passed = len(passed)
    full_csv = folder / "candidates_all.csv"
    _cand_table(passed).drop(columns=["Decision", "Decision reason"]).to_csv(full_csv, index=False)
    groups = {k: passed[passed["category"] == k] for k in CANDIDATE_SHEETS}
    counts = {k: len(v) for k, v in groups.items()}
    tables = {k: _cand_table(v.head(excel_rows)) for k, v in groups.items()}
    cand_out = tables["shortlist"]
    merged_all = merged
    shown = pd.concat([v.head(excel_rows) for v in groups.values()])["property_id"]
    merged = merged[merged["property_id"].isin(shown)]

    rejected = merged_all[merged_all["passed"] == 0]
    reasons = rejected["failed_rules"].map(json.loads).explode().dropna()
    reason_counts = reasons.str.replace(r"\$[\d,]+", "$X", regex=True).value_counts()

    # Submarket intelligence: measured facts per submarket (no rankings implied).
    res = merged_all[merged_all["property_type"].isin(["single_family", "multi_unit", "condo"])] \
        if "property_type" in merged_all.columns else merged_all.iloc[0:0]
    sub_rows = []
    for name, grp in res.groupby("submarket"):
        tot = pd.to_numeric(grp.get("total_assessed_value"), errors="coerce")
        sf = grp[grp["property_type"] == "single_family"]
        sf_tot = pd.to_numeric(sf.get("total_assessed_value"), errors="coerce")
        sigs = grp["signal_keys"].fillna("[]").map(json.loads) if "signal_keys" in grp else pd.Series([[]] * len(grp))
        sub_rows.append({
            "Submarket": name,
            "Residential parcels": len(grp),
            "Single-family": len(sf),
            "Condo units": int((grp["property_type"] == "condo").sum()),
            "Multi-unit": int((grp["property_type"] == "multi_unit").sum()),
            "Leasehold share": round(float((grp.get("tenure") == "leasehold").mean()), 3),
            "Median total assessed, single-family ($)": float(sf_tot.median()) if sf_tot.notna().any() else None,
            "Median total assessed, all residential ($)": float(tot.median()) if tot.notna().any() else None,
            "Absentee-owner share": round(float(sigs.map(lambda k: "absentee_owner" in k).mean()), 3) if len(grp) else None,
            "On shortlist": int((grp["category"] == "shortlist").sum()),
            "Closed sales on file": int(pd.to_numeric(grp.get("last_sale_price"), errors="coerce").notna().sum()),
            "Active listings on file": int(pd.to_numeric(grp.get("current_asking_price"), errors="coerce").notna().sum()),
            "Median days on market": None,
            "Sale-to-list ratio": None,
        })
    submarkets = pd.DataFrame(sub_rows)
    if not submarkets.empty:
        submarkets = submarkets.sort_values("Residential parcels", ascending=False)

    prop_db = pd.DataFrame({
        "Property ID": merged["property_id"],
        "TMK": col("tmk_display"),
        "Address": merged["address"],
        "Address source": col("address_source"),
        "Submarket": merged["submarket"],
        "Type": [_label(v, k) for v, k in zip(col("property_type"), col("property_type__kind"))],
        "Raw class": col("raw_property_class"),
        "Tenure": [_label(v, k) for v, k in zip(col("tenure"), col("tenure__kind"))],
        "Assessed land ($)": pd.to_numeric(col("assessed_land_value"), errors="coerce"),
        "Assessed improvements ($)": pd.to_numeric(col("assessed_improvement_value"), errors="coerce"),
        "Year built": col("year_built"),
        "Owner(s)": col("owner_names").map(_join_list),
        "Category": merged["category"],
        "Research score parts": col("research_components").map(lambda v: "; ".join(f"{k} {p}" for k, p in json.loads(v).items()) if isinstance(v, str) else ""),
        "Failed rules": merged["failed_rules"].map(_join_list),
        "Data": merged["is_demo"].map(lambda d: "DEMO (not real)" if int(d) else "live"),
    })

    since = (date.today() - timedelta(days=730)).isoformat()
    sales = pd.DataFrame([dict(r) for r in conn.execute("""
        SELECT p.parcel_id AS "Parcel", p.address AS Address, t.sale_date AS "Sale date", t.price AS "Price ($)",
               t.sale_type AS "Sale type", t.instrument AS "Instrument", t.validity_code AS "City validity code",
               CASE t.arms_length WHEN 1 THEN 'yes' WHEN 0 THEN 'no' ELSE 'unknown' END AS "Arm's length",
               t.arms_length_reason AS "Reason", t.deed_ref AS "Deed ref"
        FROM transactions t JOIN properties p ON p.property_id = t.property_id
        WHERE p.market_id = ? AND t.sale_date >= ?
        ORDER BY t.sale_date DESC""", (market_id, since))])
    sources = pd.DataFrame([dict(r) for r in conn.execute("""
        SELECT sr.source_id AS Source, s.name AS Name, sr.retrieved_at AS Retrieved, sr.row_count AS Rows,
               sr.file_path AS File, CASE sr.is_demo WHEN 1 THEN 'DEMO' ELSE 'live' END AS Data, s.terms AS Terms
        FROM source_records sr LEFT JOIN sources s ON s.source_id = sr.source_id ORDER BY sr.record_id DESC""")])

    inv_ready = int(pd.to_numeric(passed.get("investment_score"), errors="coerce").notna().sum()) if "investment_score" in passed else 0
    summary = [
        ("Report date", today),
        ("Market", market_name),
        ("Screen run", run_id),
        ("Properties screened", len(merged_all)),
        ("Shortlist", counts["shortlist"]),
        ("Outside price range (flagged separately)", counts["outside_range"]),
        ("Leasehold research (separate list)", counts["leasehold_research"]),
        ("Rejected", int((merged_all["passed"] == 0).sum())),
        ("With an investment score", f"{inv_ready} (needs ARV, renovation cost, comps, asking price and buyer demand)"),
        ("Rows in this workbook", f"top {excel_rows} per list by research priority; all {n_passed} in candidates_all.csv"),
        ("Research cost today ($)", 0.0),
        ("Contains demo data", "YES - numbers are synthetic, not research" if demo_present else "no"),
    ]
    dash = pd.DataFrame(summary, columns=["Metric", "Value"])
    reasons_df = reason_counts.rename_axis("Top rejection reasons").reset_index(name="Count")

    xlsx = folder / "daily.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as xw:
        dash.to_excel(xw, sheet_name="Dashboard", index=False)
        reasons_df.to_excel(xw, sheet_name="Dashboard", index=False, startrow=len(dash) + 2)
        for key, sheet in CANDIDATE_SHEETS.items():
            tables[key].to_excel(xw, sheet_name=sheet, index=False)
        (submarkets if not submarkets.empty else pd.DataFrame({"Note": ["No submarket data"]})).to_excel(
            xw, sheet_name="Submarkets", index=False)
        prop_db.to_excel(xw, sheet_name="Property database", index=False)
        (sales if not sales.empty else pd.DataFrame({"Note": ["No sales in the last 24 months"]})).to_excel(
            xw, sheet_name="Sales, last 24 months", index=False)
        sources.to_excel(xw, sheet_name="Source log", index=False)
    _format(xlsx, demo_present, {sheet: len(tables[k]) for k, sheet in CANDIDATE_SHEETS.items()})

    md = folder / "daily.md"
    md.write_text(_markdown(summary, reasons_df, cand_out.head(top_n), demo_present, submarkets), encoding="utf-8")
    return ReportPaths(xlsx, md)


def _format(path: Path, demo: bool, cand_counts: dict[str, int]) -> None:
    wb = load_workbook(path)
    for ws in wb.worksheets:
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = HEADER_FILL
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
        if ws.max_row > 1 and ws.title != "Dashboard":
            ws.auto_filter.ref = ws.dimensions
        for idx, column in enumerate(ws.columns, start=1):
            width = max((len(str(c.value)) for c in column if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(idx)].width = min(max(10, width + 2), 60)
        for row in ws.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, (int, float)) and "($)" in str(ws.cell(1, c.column).value):
                    c.number_format = '"$"#,##0'
    for sheet, n_cands in cand_counts.items():
        _format_candidates(wb[sheet], n_cands)
    if demo:
        d = wb["Dashboard"]
        d.insert_rows(1)
        d["A1"] = "DEMO DATA PRESENT - synthetic numbers, not real research"
        d["A1"].font = Font(bold=True, color="9C0006")
        d["A1"].fill = DEMO_FILL
    wb.save(path)


def _format_candidates(ws, n_cands: int) -> None:
    if n_cands:
        last = n_cands + 1
        headers = {c.value: c.column_letter for c in ws[1]}
        miss = headers["Missing information"]
        ws.conditional_formatting.add(f"A2:{ws.max_column and get_column_letter(ws.max_column)}{last}",
                                      FormulaRule(formula=[f'LEN(${miss}2)>0'], fill=FLAG_FILL))
        dv = DataValidation(type="list", formula1='"approve,reject,investigate,watch"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{headers['Decision']}2:{headers['Decision']}{last}")


def _money(v) -> str:
    return "UNKNOWN" if v is None or pd.isna(v) else f"${v:,.0f}"


def _markdown(summary, reasons_df, top, demo: bool, submarkets: pd.DataFrame | None = None) -> str:
    lines = []
    if demo:
        lines += ["> **DEMO DATA PRESENT.** Synthetic numbers for testing, not real research.", ""]
    lines += [f"# Daily research report, {summary[0][1]}", ""]
    lines += [f"- **{k}:** {v}" for k, v in summary[1:]]
    lines += ["", "## Top rejection reasons", ""]
    lines += [f"- {r['Top rejection reasons']}: {r['Count']}" for _, r in reasons_df.head(8).iterrows()] or ["- none"]
    if submarkets is not None and not submarkets.empty:
        lines += ["", "## Submarkets (measured facts, not rankings)", "",
                  "| Submarket | Residential parcels | Median assessed SF | Absentee share | Shortlist | Sales on file |",
                  "|---|---|---|---|---|---|"]
        for _, r in submarkets.iterrows():
            lines.append(f"| {r['Submarket']} | {r['Residential parcels']:,} | {_money(r['Median total assessed, single-family ($)'])} | "
                         f"{r['Absentee-owner share']:.0%} | {r['On shortlist']:,} | {r['Closed sales on file']} |")
    lines += ["", f"## Top {len(top)} shortlist properties by research priority", "",
              "Research priority says what to look at next, not what is profitable. Signals are observable facts, "
              "not evidence that an owner wants to sell. Assessed values are not asking prices. Verify before acting.", "",
              "| ID | TMK | Address | Submarket | Type | Research priority | Total assessed | Asking | Investment score | Signals |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in top.iterrows():
        inv = "blank (needs evidence)" if pd.isna(r["Investment score (0-100)"]) else f"{r['Investment score (0-100)']:.0f}"
        lines.append(f"| {r['Property ID']} | {r['TMK']} | {r['Address'] or 'UNKNOWN'} | {r['Submarket']} | {r['Type']} | "
                     f"{r['Research priority (0-100)']:.0f} | {_money(r['Total assessed ($)'])} | {_money(r['Current asking price ($)'])} | "
                     f"{inv} | {r['Signals'] or '-'} |")
    lines += ["", "Record decisions with `agent decide <ID> approve|reject|investigate|watch --reason \"...\"` "
              "or fill the Decision column in daily.xlsx and run `agent import-decisions <file>`.", ""]
    return "\n".join(lines)
