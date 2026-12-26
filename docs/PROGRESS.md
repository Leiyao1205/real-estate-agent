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

### 2026-12-23: owner's 20-parcel check and new criteria

- Owner's check (before fixes): address 17/20, owner 19/20, land, building and tenure 20/20.
- Causes: lots with several address points (picked the wrong one), missing condo unit / lot labels,
  leading zeros in house numbers, a trustee listed twice. Fixed: addresses now come from the City's
  PropertyReportInfo location-address table (TY2024), which gives the official page's address for all 20
  sample parcels; fallback rules for parcels not in it; trustee duplicate dropped.
- Criteria per market and type in config; assessed value never excludes without an asking price;
  leasehold and outside-range lists; deal.yaml with fee scenarios.
- Separate price fields (valuations table, property_price_fields view); research priority and investment
  scores (investment blank until evidence exists); 16 Oahu submarkets via City-published realtor polygons.
- Live run: 327,321 parcels; shortlist 265,129 (ranked by research priority), leasehold research 9,686,
  rejected 52,506; 0 investment scores (no ARV, rehab, comps, asking prices or buyer data yet). 66 tests.

### 2026-12-23: Worcester loaded (MassGIS, free)

- `agent fetch-worcester`: MassGIS Level 3 parcels for Worcester + 9 towns (Shrewsbury, Auburn, Millbury,
  Leicester, Holden, Grafton, West Boylston, Paxton, Boylston): 81,778 single-family, condo, 2- and 3-family
  parcels with FY2026 values, owner, mailing address, building facts and the latest recorded sale (81,706).
- Latest sale only, no arm's-length code (stored as unknown; under $1,000 marked non-market).
- Submarkets: each town; Worcester by ZIP until neighborhood boundaries are chosen. 4-unit (code 111) not loaded.
- Commands take `--market oahu|worcester`; reports go to reports/<date>/<market>/.

### 2026-12-23: first RentCast request

- 1 request (49 left in the 31-day window): 500 active Honolulu sale listings (434 condo, 40 SF, 11 MF, 15 land).
- First match pass paired some listings with the wrong condo unit (fuzzy match ignored unit numbers). Fixed:
  units must match exactly and ambiguous matches are refused. 422 of 500 matched; 78 unmatched (mostly land
  or addresses not in the parcel data). Price/assessed median 1.01; outliers are leasehold units and new towers
  whose TY2026 assessment predates the building.
- Oahu rescreen: 103 shortlist parcels now have an asking price in range; 21 flagged outside range.

### 2026-12-24: City sales file (records request)

- The City's reply: Sales.txt (2,123,507 rows, fixed width, 50 bytes) plus the Dept. of Finance layout sheet.
  Layout written up in docs/city_sales_layout.md. Importer: `agent import-city-sales <file>`.
- Price is in the file for 998,665 rows; the rest are deeds with no price. Sales run 1984 to 16 Nov 2026.
- Loaded 930,918 priced sales on 266k current Oahu parcels. Skipped: 25,125 rows the City marks duplicate (99),
  64,982 rows on parcels no longer in the City tables (retired or consolidated), 21 malformed rows.
- Arm's length follows the City's validity code: 320,326 valid, 350,503 not, 260,089 never coded.
  Since 1 Jan 2024: 15,649 valid sales. 2025 valid land-and-building medians: single family $1.24M (1,673),
  condo $565k (3,199), close to published island medians.
- Each parcel also gets its last recorded transfer date (any deed, priced or not): 316,932 parcels.
- City answered the code question (full code list + email): 0A/0B valid; CV/HX/blank unknown. Applied with
  `agent import-city-sales <file> --reclassify`: 8,238 sales changed (mostly 7D to unknown, 33 to not valid).
  Now 320,326 valid, 344,097 not, 266,495 unknown.
- Rescreened Oahu: long ownership now measured from real sale dates. Verification sample adds a last-sale column.

### 2026-12-26: owner's last-sale check

- Owner's 20-home check: address, owner, land, building, tenure 19/19; last sale 18/19; 1 parcel skipped (no
  confirmed address). The check file had shown the latest deed of any kind, so token deeds ($1, $100, $1,000
  quitclaims) appeared as "last sale". Reports already skipped deeds marked non-market; the check file now shows
  the same last market sale as the reports, plus the latest recorded transfer separately for context.
- The City often records one sale twice: a coded row and an uncoded CV/HX copy (same price, days apart). The
  uncoded copy now takes the coded row's verdict (121,104 copies), so it can no longer pass as an unknown sale.
- Last-sale label says when the sale was leasehold or lease fee (not a fee-simple price).
- Parcels without a confirmed address are not sampled and sort after addressed parcels in the workbook
  (column "Address confirmed"); they stay in candidates_all.csv.

Pending:
- Data gaps, in owner's order: closed sales, asking prices and listing status, comps, condition and
  renovation estimates, buyer preferences. Source investigation runs in a separate thread.
- Phase 3: comps, ARV, renovation model, MAO, investment score inputs
- Worcester: neighborhood boundaries for the city; owner spot-check of the Worcester verification sample
## Known limitations

- Open-data assessments are TY2026; official pages already show TY2027.
- Condo unit addresses are not in the open data.
- City sales: 7D (unable to verify) is treated as unknown by the agent's choice. Leasehold and lease-fee sales must not be used as fee-simple comps (sale_type column).
- Zoning (SEPARATIONS) is old; property type confidence is medium.
- Tenure is inferred from owner types; confidence medium.
- The signal count is a sort key, not a validated score.
