# City sales file layout (Oahu)

Source: City & County of Honolulu records request reply, received 2026-12-24 (Sales.txt and the
Dept. of Finance "SALES DATA LAYOUT" sheet, last saved 2019). Fixed width, 50 bytes per line, CRLF.

| Bytes | Field | Notes |
|---|---|---|
| 1 | Island | 1 = Oahu (2 Maui, 3 Hawaii, 4 Kauai) |
| 2-13 | TMK | zone (1), section (1), plat (3), parcel (3), CPR/HPR unit (4); same as our parcel_id |
| 14-23 | Sale date | dd-MON-yy; two-digit years after the current year are 19xx |
| 24 | Sale type | 1 land only, 2 land and buildings, 3 lease fee, 4 leasehold, 5 building only (6, 7 appear but are not in the layout) |
| 26-35 | Amount | whole dollars, zero padded; blank when the deed carried no price |
| 36-37 | Instrument | A agreement of sale on fee, D fee conveyance, L lease, M agreement of sale on lease |
| 38-39 | Validity | 0 valid; 1 additional parcels; 10/11/12 valid with multiple buildings/classes/parcels; 2 not open market; 3 changed after sale; 4 related parties; 5 liquidation or forced sale; 6 abnormal financing; 7 other; 8 developer sale; 9 lease fee; 99 duplicate; CV/HX CAMA sales history; X valid sales history |

## Validity code list (City, received 2026-12-24)

The City sent its full code list (data/raw/oahu/city_sales/Validation_Codes.docx) and answered by email that 0A and 0B
count as valid open-market sales, and that CV, HX and blank should be treated as unknown (appraisers sometimes forgot
to pick a code).

| Agent treats as | Codes |
|---|---|
| Valid (arm's length yes) | 0 valid; 0A price adjusted; 0B City unable to verify; 10, 11, 12 valid with multiple buildings/classes/parcels; X valid, converted from MAS |
| Not valid (arm's length no) | 1, 1A deed restriction, 1B agreement of sale, 1C special assessment, 1D government restrictions; 2; 3, 33 changed after sale; 4, 4A nonprofit, 4B exchange, 4C partial interest; 5, 5A condemnation, 5B foreclosure, 5C court order; 6; 7, 7A nominal, 7B no price or conveyance tax, 7C no price exempt, 7S short sale; 8 developer; 9 lease fee, 9A subject to lease |
| Unknown | CV, HX, blank; 7D unable to verify (agent's choice: not verified is not the same as not open-market) |
| Skipped | 99 duplicate |

Any price under $1,000 is marked not arm's length regardless of code.
