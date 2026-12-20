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
- SQLite schema (migrations 0001, 0002), migration runner, backups via SQLite backup API
- Kill switch (settings flag or STOP file); unapproved sources refused
- TMK parser (8, 9, 12, 13 digit and separated forms; CPR condo units)
- Address normalization with Hawaiian diacritics and hyphenated house numbers
- Live Oahu load from the City's official ArcGIS REST tables (`agent fetch-oahu`): ASMTGIS assessments,
  OWNDAT + OWNERTYPE owners, SEPARATIONS zoning, City address points. About 4.5 minutes, resumable.
- Idempotent ingestion with observation history and provenance (kind, source record, tax year)
- Manual imports for listings and sales with validation, matching and arm's-length screen
- Deterministic screens (type, tenure, assessed band, excluded public/DHHL owners) and signals
  (absentee, long ownership, low building share, listed)
- Excel and Markdown reports; full candidate list as CSV; link to each official parcel page
- Data quality report and random verification sample (`agent quality`, `agent import-verification`)
- Decision recording via CLI and workbook import
- Synthetic DEMO data generator; 50 tests passing

Live run 2026-12-20: 327,321 parcels; 203,495 pass the default screens (band is a placeholder);
18,394 have 2+ signals. Coverage: assessed 99.5%, owner 100%, mailing 83.3%, tenure 98.2%,
type 96.1%, site address 49.4% (condo units excluded on purpose, see below), sales 0%.

### Accuracy spot checks against the official parcel pages (qPublic, viewed manually)

| Parcel | What matched | What was wrong | Fix |
|---|---|---|---|
| 1-7-039-024 | Address, owner, tenure | Only 1 of 2 owners stored; values are TY2026 vs page TY2027 | All OWNERTYPE names kept; tax year shown in reports |
| 1-9-5-086:004:0003 (CPR) | Owner | Address was another unit's address point | CPR units get no site address; project address shown |
| 1-8-7-033-014 | Owner, tenure | Hawaiian Home Lands passed as fee simple open-market | Public and DHHL owners excluded |

Earlier fix: OWNDAT addr* fields are the owner's mailing address, not the site; site comes from address points.

Pending:
- Owner fills in reports/<date>/verification_sample.csv (20 random parcels) and imports it
- Price band, areas and deal assumptions from owner (defaults in config/markets/oahu.yaml)
- Sales history: not in open data; manual per-parcel import only. Look for an approved bulk source.
- Phase 3: comps, ARV, underwriting, risk

## Known limitations

- Open-data assessments are TY2026; official pages already show TY2027.
- Condo unit addresses are not in the open data.
- Zoning (SEPARATIONS) is old; property type confidence is medium.
- Tenure is inferred from owner types; confidence medium.
- The signal count is a sort key, not a validated score.
