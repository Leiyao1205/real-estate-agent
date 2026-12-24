# Real estate wholesaling research agent

A research-only, semi-autonomous research tool for real estate wholesaling on Oahu (Worcester, MA later).
It collects public data, screens properties with transparent rules, and produces a daily Excel and Markdown
report for **you** to verify. It never contacts anyone, signs anything, or spends money on its own.

Phase 1 architecture and feasibility: see the project doc "Wholesaling research agent: Phase 1 architecture
and feasibility". Current status: [docs/PROGRESS.md](docs/PROGRESS.md).

## Status: Phase 2 (Oahu MVP, $0) in progress

Works today: database and migrations, TMK parsing, address matching, HOLIS CSV ingestion (field names still
to be verified against the real files), manual listing and sales imports, deterministic screens, Excel and
Markdown reports, decision recording, kill switch, backups, synthetic demo data. 43 automated tests pass.

Not yet: live Oahu data check (see "Data spike" below), valuation, underwriting, AI, paid APIs, scheduling.

## Setup on Windows 11

1. Install Python 3.12 from https://www.python.org/downloads/ (tick "Add python.exe to PATH").
2. Install Git from https://git-scm.com/download/win.
3. In PowerShell:

```powershell
git clone https://github.com/<your-username>/real-estate-agent.git
cd real-estate-agent
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -e ".[dev]"
pytest                             # should print "43 passed"
agent demo --reset                 # builds a DEMO report in reports\<today>\
```

Open `reports\<today>\daily.xlsx`. Everything in it is marked **DEMO** and is synthetic.

## Daily use (live Oahu data)

```powershell
agent fetch-oahu                       # download City tables (about 6 min), normalize, ingest
agent fetch-worcester                  # MassGIS parcels for Worcester + 9 towns (about 2 min)
agent daily --market oahu              # screen + scores + report + data quality + verification sample + backup
agent daily --market worcester
agent import-city-sales data\raw\oahu\city_sales\Sales_2026-12-24.txt   # City sales file from the records request (about 30 s)
agent import sales my_sales.csv        # tmk,sale_date,price,deed_ref (any other sales you find)
agent import listings my_listings.csv  # tmk or address,price,days_on_market,status,url,notes
agent decide 48 investigate --reason "drive by Saturday"
agent import-decisions reports\2026-12-20\daily.xlsx
```

## Checking accuracy

Each `agent daily` or `agent quality` run writes `reports\<today>\data_quality.md` and
`verification_sample.csv` (20 random parcels that passed the screens). Open each row's official parcel page,
compare, and type Y or N in the `_matches` columns. Compare values against the **same tax year** as
`our_tax_year` (the official page also lists the newer year). Then run
`agent import-verification reports\<today>\verification_sample.csv`; match rates appear in the next quality report.
The official pages are for manual viewing only; the agent never scrapes them.

Where to look on the official page:
- **Tenure:** the page has no "tenure" or "fee simple" field. Look at the role next to each name under
  **Owner Information**. Only "Fee Owner" rows means fee simple; any "Lessee" row means leasehold (the land is
  leased from the fee owner, as in 2888 Ala Ilima St #2809, parcel 1-1-062-024:0284). The Sales Information
  section shows the same thing: lease assignments are typed LEASE, outright sales FEE CONVEYANCE.
- **Values:** the table shows the newest tax year (2027). Click **Show Historical Tax Years** to see the 2026 row.
- A blank role next to a name (for example a spouse or trustee) is normal and is not a lessee.

## Search criteria and scores

- **Criteria** are in `config/markets/oahu.yaml` and `config/markets/worcester.yaml`: price range and priority per
  property type, tenure, leasehold handling, outside-range flagging, excluded public owners, signals and submarkets.
  Deal assumptions (assignment fee target and scenarios, ranking factors) are in `config/deal.yaml`.
  The agent proposes changes for your approval; it never edits these files itself.
- **Price ranges are asking prices.** With no asking price, the assessed value is only a preliminary indicator:
  it adds or withholds research-priority points and never excludes a parcel.
- **Lists:** Candidates (shortlist), Outside price range (flagged separately), Leasehold research.
- **Research priority (0-100)** ranks what to research next from evidence available now (`config/scoring.yaml`).
- **Investment score (0-100)** stays blank until ARV, renovation cost, comparable sales, a purchase basis and
  verified buyer demand all exist with enough confidence. Missing data never adds points.
- **Price fields** are kept separate and never substituted: assessed land, assessed improvements, total assessed,
  last sale price, current asking price, estimated as-is value, estimated ARV, estimated renovation cost,
  maximum allowable offer, negotiated purchase price (view `property_price_fields`).

## RentCast (owner's account; hard usage limit)

RentCast charges $0.20 per request after 50 a month and has no cap of its own, so the agent enforces one
(`config/budgets.yaml`, `rentcast`): at most 50 requests in any rolling 31 days (covers every billing month),
at most 5 per command, no automatic retries, every attempt counted before it is sent (failures too), and the
kill switch and source approval checked before each request. Same-day repeats are served from the saved response.

On your Windows PC, store the key once in Windows Credential Manager (hidden prompt, never saved in the project):

```powershell
agent rentcast-set-key
agent rentcast-usage                                  # used / left
agent rentcast-listings --market oahu --city Honolulu # 1 request = up to 500 active listings
```

In a Claude cloud session the key is a network secret for `api.rentcast.io` (header `X-Api-Key`), which the
session's proxy adds to requests; the code never sees it (`RENTCAST_AUTH=proxy`).

## Safety controls

- **Kill switch:** set `enabled: false` in `config/settings.yaml`, or create an empty file named `STOP` in the
  project folder. Every command halts before doing anything.
- **Research-only:** no code exists to send messages, sign, or pay.
- **Provenance:** every value is stored with its source file, retrieval time and kind
  (verified, calculated, estimate, assumption, unknown). Missing values show as UNKNOWN, never zero.
- **Secrets:** API keys (Phase 4+) go in `.env`, which Git ignores. Copy `.env.example`.
- **Signals are not motives:** an absentee owner or long ownership is an observable fact, not evidence that
  anyone wants to sell. Protected characteristics and demographic proxies are never used.

## Project layout

```
config/            settings, budgets, scoring, sources registry, markets/oahu.yaml
src/agent/         cli, config, db (schema, migrations, store), normalize (tmk, address, class),
                   collectors (honolulu ArcGIS, holis csv), quality, imports (manual csv), discovery (screens), reporting, decisions, demo
tests/             pytest suite
data/              raw, processed, cache, backups (all git-ignored)
reports/           daily outputs (git-ignored)
docs/              PROGRESS.md, DECISIONS.md
```

## Operating cost

Phase 2 costs $0: free public data, local processing, no AI or paid APIs.
