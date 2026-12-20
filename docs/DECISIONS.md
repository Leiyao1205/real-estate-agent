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

