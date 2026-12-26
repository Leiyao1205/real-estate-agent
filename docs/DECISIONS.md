# Decisions log

| Date | Decision | By | Notes |
|---|---|---|---|
| 2026-12-20 | Oahu first, Worcester in Phase 7 | Owner | Owner is on island; in-person verification is cheap |
| 2026-12-20 | Private GitHub repository | Owner | |
| 2026-12-20 | Research-only mode; no outreach features until attorney review per state | Design | HRS 467-1 option clause; MA c.112 §87RR |
| 2026-12-20 | SQLite + plain SQL migrations, no ORM | Design | Simple, zero cost, easy backup |
| 2026-12-20 | Manual CSV download for HOLIS until terms verified | Design | Do not assume public access permits automation |
| 2026-12-20 | Hawaii time (Pacific/Honolulu) default | Design | |
| 2026-12-20 | Approve City ArcGIS REST tables (CadastralTables, Address Points) for automated download | Design | Official City open-data service; paged within maxRecordCount, 0.2 s pause, one daily pull; raw files kept for provenance |
| 2026-12-20 | qPublic parcel pages for manual verification only, never scraped | Design | Schneider terms restrict data use |
| 2026-12-20 | Condo/CPR units get no site address | Design | Spot check showed the lot address points do not identify the unit |
| 2026-12-20 | Exclude Hawaiian Home Lands, State, City and federal owners | Design | Not open-market; spot check found DHHL passing |
| 2026-12-23 | Price ranges per market and property type in config/markets/*.yaml (Oahu SF $400k-$1.1M, MF $600k-$1.5M, fee-simple condo $200k-$500k; Worcester SF $150k-$450k, MF $250k-$700k, condo $100k-$300k) | Owner | Asking-price ranges; screening preferences, not acquisition limits |
| 2026-12-23 | Assessed value is a preliminary indicator only; it never excludes a parcel whose asking price is unknown | Owner | |
| 2026-12-23 | Leasehold is a separate research list, off the shortlist unless approved (config flag) | Owner | |
| 2026-12-23 | Outside-range asking prices flagged separately (within 25%, 2+ signals until Phase 3 can measure profit) | Owner + Design | Placeholder rule, to be replaced by investment score |
| 2026-12-23 | Assignment fee target $10,000, scenarios $5k-$30k (config/deal.yaml); larger fees never outrank viability | Owner | |
| 2026-12-23 | Nine separate price fields; estimates live in a valuations table with type, kind, method and confidence | Owner | DB constraint rejects unknown types; negotiated price must be verified |
| 2026-12-23 | Two scores: research priority (evidence now) and investment opportunity (blank until ARV, rehab, comps, purchase basis and buyer demand exist) | Owner | Missing data adds no points |
| 2026-12-23 | Island-wide Oahu with 16 candidate submarkets via City-published Board of Realtors neighborhood polygons (2012) | Owner + Design | Not rankings; measured from data |
| 2026-12-23 | Addresses from City PropertyReportInfo location-address table (TY2024) first | Design | Matched 9 of 9 official pages, incl. the 4 the owner's check flagged |
| 2026-12-23 | Owner's 20-parcel check: address 17/20, owner 19/20, values and tenure 20/20 | Owner | Causes fixed: multi-address lots, missing unit/lot labels, leading zeros, trustee duplicate |
| 2026-12-23 | Approve MassGIS Level 3 parcels for Worcester + 9 surrounding towns | Design | Free official state service; latest recorded sale gives Worcester-area sales history at $0 |
| 2026-12-23 | A building value of $0 on a residential parcel is a note to check, not a "dated improvements" signal | Design | Found at top of Worcester ranking |
| 2026-12-23 | Worcester improvements = MassGIS BLDG_VAL + OTHER_VAL (matches Vision "Improvements"); parts kept separately | Owner check | 9/9 building mismatches had extra features; one Auburn parcel matched building-only |
| 2026-12-23 | RentCast approved with a hard cap: 50 requests per rolling 31 days, 5 per run, no retries, attempts counted before sending | Owner | Owner: "make sure the usage is kept to a limit" |
| 2026-12-23 | RentCast key: Windows Credential Manager locally; cloud network secret in sessions; never in repo, logs or DB | Design | |
| 2026-12-24 | Oahu sales history from the City sales file (records request); arm's length taken from the City's validity code (0/10/11/12/X valid, 1-9 not, CV/HX/blank unknown) | Owner + Design | Raw code, sale type and instrument kept on every sale |
| 2026-12-24 | Report sales sheet shows the market's last 24 months only (all sales stay in the DB) | Design | ~930k rows would exceed a usable sheet |
| 2026-12-24 | Apply the City's full validity code list: 0A/0B valid (City email), CV/HX/blank unknown (City email), 33 not valid, 7D unknown | City + Design | 7D means unverified, not invalid; 0B kept valid per City even though unverified |
| 2026-12-26 | Last sale = latest sale not marked non-market; uncoded duplicate of a coded City sale (same price, within 90 days) takes the coded verdict | Owner check + Design | Token quitclaims no longer shown as last sale |
| 2026-12-26 | Parcels with no confirmed address: kept in data, left out of verification samples, sorted after addressed leads | Design | Can't be checked or contacted reliably |
