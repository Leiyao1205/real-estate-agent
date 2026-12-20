# Progress

Hand-off file for any future session or developer. Update at the end of every work session.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Architecture and feasibility (project doc) | Done 2026-12-20 |
| 2 | Oahu MVP, $0: ingestion, screens, reports | In progress |
| 3 | Comps, ARV, underwriting, risk, backtest | Not started |
| 4 | AI providers, budget gate, RentCast | Not started; needs owner approval for paid accounts |
| 5 | Buyers, professional directory, pipeline | Not started; outreach locked until attorney review |
| 6 | Scheduling, measurement, cost-performance | Not started |
| 7 | Worcester expansion | Not started |

## Phase 2 status (2026-12-20)

Done:
- SQLite schema (migration 0001), migration runner, backups via SQLite backup API
- Kill switch (settings flag or STOP file); unapproved sources refused
- TMK parser (8, 9, 12, 13 digit and separated forms; CPR condo units)
- Address normalization with Hawaiian diacritics and hyphenated house numbers
- HOLIS assessment and owner CSV ingestion, idempotent, with observation history
- Manual imports for listings and sales with validation, matching and arm's-length screen
- Deterministic screens (type, tenure, assessed band) and signals (absentee, long ownership, low building share, listed)
- Excel (Dashboard, Candidates, Property database, Imported sales, Source log) and Markdown reports
- Decision recording via CLI and workbook import
- Synthetic DEMO data generator; 43 tests passing

Pending:
- Data spike: real HOLIS column names, refresh dates, terms; then approve sources
- Price band and areas from owner (defaults in config/markets/oahu.yaml)
- Check whether any bulk Oahu sales data exists

## Known limitations

- HOLIS field_map names are placeholders until the data spike.
- Oahu sales come only from manual per-parcel lookups for now.
- Property class mapping cannot tell single-family from multi-unit without a unit count field.
- The signal count is a sort key, not a validated score.
