"""Daily report: Excel workbook + Markdown summary from the latest screen run."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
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


def _latest_run(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT job_id FROM jobs WHERE job_type='screen' AND status='succeeded' "
                       "ORDER BY job_id DESC LIMIT 1").fetchone()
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


def build(conn: sqlite3.Connection, out_dir: Path, market_name: str, top_n: int = 25,
          excel_rows: int = 500) -> ReportPaths:
    run_id = _latest_run(conn)
    today = date.today().isoformat()
    folder = out_dir / today
    folder.mkdir(parents=True, exist_ok=True)

    sr = pd.DataFrame([dict(r) for r in conn.execute("SELECT * FROM screen_results WHERE run_id=?", (run_id,))])
    facts = _fact_frame(conn)
    demo_present = bool(facts["is_demo"].astype(int).any()) if not facts.empty else False
    merged = sr.merge(facts, on="property_id", how="left")

    def col(name):
        return merged[name] if name in merged.columns else pd.Series([None] * len(merged))

    cands = merged[merged["passed"] == 1].copy()
    cands = cands.sort_values(["signal_count", "property_id"], ascending=[False, True])
    n_passed = len(cands)
    full_csv = folder / "candidates_all.csv"
    cands.drop(columns=[c for c in cands.columns if c.endswith("__kind")]).to_csv(full_csv, index=False)
    cands = cands.head(excel_rows)
    merged_all = merged
    merged = merged[merged["property_id"].isin(cands["property_id"])]
    cand_out = pd.DataFrame({
        "Property ID": cands["property_id"],
        "TMK": cands.get("tmk_display", cands["parcel_id"]),
        "Address": [a if isinstance(a, str) and a else (f"{pa} (in project; unit address not in open data)" if isinstance(pa, str) and pa else "UNKNOWN")
                    for a, pa in zip(cands["address"], cands.get("project_address", pd.Series([None] * len(cands), index=cands.index)))],
        "Type": cands.get("property_type"),
        "Tenure": cands.get("tenure").fillna("UNKNOWN") if "tenure" in cands else "UNKNOWN",
        "Assessed total ($)": pd.to_numeric(cands.get("assessed_total"), errors="coerce"),
        "Tax year of assessment": cands.get("assessed_land__year"),
        "Owner(s)": cands.get("owner_names").map(lambda v: "; ".join(json.loads(v)) if isinstance(v, str) and v.startswith("[") else v) if "owner_names" in cands else None,
        "Official parcel page": cands["parcel_id"].map(lambda p: f"https://qpublic.schneidercorp.com/Application.aspx?AppID=1045&PageTypeID=4&KeyValue={p}"),
        "Signals": cands["signals"].map(lambda s: "; ".join(json.loads(s))),
        "Signal count": cands["signal_count"],
        "Missing information": cands["missing"].map(lambda s: "; ".join(json.loads(s))),
        "Data": cands["is_demo"].map(lambda d: "DEMO (not real)" if int(d) else "live"),
        "Decision": "",
        "Decision reason": "",
    })

    rejected = merged_all[merged_all["passed"] == 0]
    reasons = rejected["failed_rules"].map(json.loads).explode().dropna()
    reason_counts = reasons.str.replace(r"\$[\d,]+", "$X", regex=True).value_counts()

    prop_db = pd.DataFrame({
        "Property ID": merged["property_id"],
        "TMK": col("tmk_display"),
        "Address": merged["address"],
        "Type": [_label(v, k) for v, k in zip(col("property_type"), col("property_type__kind"))],
        "Raw class": col("raw_property_class"),
        "Tenure": [_label(v, k) for v, k in zip(col("tenure"), col("tenure__kind"))],
        "Assessed land ($)": pd.to_numeric(col("assessed_land"), errors="coerce"),
        "Assessed building ($)": pd.to_numeric(col("assessed_building"), errors="coerce"),
        "Year built": col("year_built"),
        "Owner(s)": col("owner_names").map(lambda v: "; ".join(json.loads(v)) if isinstance(v, str) and v.startswith("[") else v),
        "Passed screens": merged["passed"].map({1: "yes", 0: "no"}),
        "Failed rules": merged["failed_rules"].map(lambda s: "; ".join(json.loads(s))),
        "Data": merged["is_demo"].map(lambda d: "DEMO (not real)" if int(d) else "live"),
    })

    sales = pd.DataFrame([dict(r) for r in conn.execute("""
        SELECT p.parcel_id AS TMK, p.address AS Address, t.sale_date AS "Sale date", t.price AS "Price ($)",
               t.deed_ref AS "Deed ref",
               CASE t.arms_length WHEN 1 THEN 'yes' WHEN 0 THEN 'no' ELSE 'unknown' END AS "Arm's length",
               t.arms_length_reason AS "Reason"
        FROM transactions t JOIN properties p ON p.property_id = t.property_id ORDER BY t.sale_date DESC""")])
    sources = pd.DataFrame([dict(r) for r in conn.execute("""
        SELECT sr.source_id AS Source, s.name AS Name, sr.retrieved_at AS Retrieved, sr.row_count AS Rows,
               sr.file_path AS File, CASE sr.is_demo WHEN 1 THEN 'DEMO' ELSE 'live' END AS Data, s.terms AS Terms
        FROM source_records sr LEFT JOIN sources s ON s.source_id = sr.source_id ORDER BY sr.record_id DESC""")])

    summary = [
        ("Report date", today),
        ("Market", market_name),
        ("Screen run", run_id),
        ("Properties screened", len(merged_all)),
        ("Passed hard screens", n_passed),
        ("Rejected", int((merged_all["passed"] == 0).sum())),
        ("Candidates with 2+ signals", int((merged_all.loc[merged_all["passed"] == 1, "signal_count"] >= 2).sum())),
        ("Rows in this workbook", f"top {len(cands)} candidates; all {n_passed} in candidates_all.csv"),
        ("Research cost today ($)", 0.0),
        ("Contains demo data", "YES - numbers are synthetic, not research" if demo_present else "no"),
    ]
    dash = pd.DataFrame(summary, columns=["Metric", "Value"])
    reasons_df = reason_counts.rename_axis("Top rejection reasons").reset_index(name="Count")

    xlsx = folder / "daily.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as xw:
        dash.to_excel(xw, sheet_name="Dashboard", index=False)
        reasons_df.to_excel(xw, sheet_name="Dashboard", index=False, startrow=len(dash) + 2)
        cand_out.to_excel(xw, sheet_name="Candidates", index=False)
        prop_db.to_excel(xw, sheet_name="Property database", index=False)
        (sales if not sales.empty else pd.DataFrame({"Note": ["No sales imported yet"]})).to_excel(
            xw, sheet_name="Imported sales", index=False)
        sources.to_excel(xw, sheet_name="Source log", index=False)
    _format(xlsx, demo_present, len(cand_out))

    md = folder / "daily.md"
    md.write_text(_markdown(summary, reasons_df, cand_out.head(top_n), demo_present), encoding="utf-8")
    return ReportPaths(xlsx, md)


def _format(path: Path, demo: bool, n_cands: int) -> None:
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
    ws = wb["Candidates"]
    if n_cands:
        last = n_cands + 1
        headers = {c.value: c.column_letter for c in ws[1]}
        miss = headers["Missing information"]
        ws.conditional_formatting.add(f"A2:{ws.max_column and get_column_letter(ws.max_column)}{last}",
                                      FormulaRule(formula=[f'LEN(${miss}2)>0'], fill=FLAG_FILL))
        dv = DataValidation(type="list", formula1='"approve,reject,investigate,watch"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{headers['Decision']}2:{headers['Decision']}{last}")
    if demo:
        d = wb["Dashboard"]
        d.insert_rows(1)
        d["A1"] = "DEMO DATA PRESENT - synthetic numbers, not real research"
        d["A1"].font = Font(bold=True, color="9C0006")
        d["A1"].fill = DEMO_FILL
    wb.save(path)


def _markdown(summary, reasons_df, top, demo: bool) -> str:
    lines = []
    if demo:
        lines += ["> **DEMO DATA PRESENT.** Synthetic numbers for testing, not real research.", ""]
    lines += [f"# Daily research report, {summary[0][1]}", ""]
    lines += [f"- **{k}:** {v}" for k, v in summary[1:]]
    lines += ["", "## Top rejection reasons", ""]
    lines += [f"- {r['Top rejection reasons']}: {r['Count']}" for _, r in reasons_df.head(8).iterrows()] or ["- none"]
    lines += ["", f"## Top {len(top)} candidates for review", "",
              "Signals are observable facts, not evidence that an owner wants to sell. Verify before acting.", "",
              "| ID | TMK | Address | Type | Assessed | Signals | Missing |", "|---|---|---|---|---|---|---|"]
    for _, r in top.iterrows():
        assessed = "UNKNOWN" if pd.isna(r["Assessed total ($)"]) else f"${r['Assessed total ($)']:,.0f}"
        lines.append(f"| {r['Property ID']} | {r['TMK']} | {r['Address'] or 'UNKNOWN'} | {r['Type']} | {assessed} | "
                     f"{r['Signals'] or '-'} | {r['Missing information'] or '-'} |")
    lines += ["", "Record decisions with `agent decide <ID> approve|reject|investigate|watch --reason \"...\"` "
              "or fill the Decision column in daily.xlsx and run `agent import-decisions <file>`.", ""]
    return "\n".join(lines)
