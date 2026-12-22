# HospitalCompare data audit — 2026-12-21

Scope: the price and hospital data the app serves (`data/cms/mrf-prices.json`, `data/cms/trilliant-prices.json`,
`data/cms/hospitals.json`, `data/seed/procedures.json`), the observation store and the `docs/` browser data.
Local `main` has no newer hospital-ranking commits than origin. Data built 2026-10-15. App offline since 2026-10-15.
Nothing was changed during this audit.

> **Status (same day): finding 1 fixed on branch `hospital-matcher-fix`.** cms-hpt.txt location names are now
> resolved against every hospital in the state (`StrictHospitalMatcher.resolve_listed_location`), the MRF's
> license_state is checked, one file may price only one hospital, and Trilliant no longer uses the system's
> cms-hpt label when the file names its own location. Offline rebuild from the same extracts: 10 hospitals
> corrected, Henry Ford St John's borrowed rows removed, 2 genuinely ambiguous names dropped (Good Samaritan
> San Jose, Intermountain St Mary's). Findings 2-7 are unchanged and await the owner.

## Built-in gates: pass

- `node --test tests/*.mjs`: 36/36 pass.
- `python etl/priceos_validate.py --strict`: 0 errors, 0 warnings (1,508 Trilliant rows, 2,945 direct rows, 6,289 observations).
- The observation store reconciles exactly with the price files. 6,384 expected − 6,289 present = 95 = 21 cash + 74 negotiated
  observations on the 74 hospital+procedure rows where a direct file supersedes Trilliant.
- The procedure codes match their procedures: the CPT codes, and MS-DRGs 451, 788, 807 and 236.
- Direct files and Trilliant agree where both cover the same hospital+procedure (74 rows, 6 hospitals):
  100% of cash prices are within ±10%, and 97% of negotiated rates are; none differ by more than 2×.
- No vintage is later than its retrieval date. No CCN in the price files is missing from the CMS hospital list.
- Search ranks like with like. Cash users are compared only on cash prices and insured users only on negotiated rates
  (`headlinePrice`). Hospitals without a price sort last.

## 1. Critical: prices attached to the wrong hospital (≈114 displayed rows, 8 hospitals)

**Root cause.** `strict_match()` (`etl/ingest_mrf_prices.py:450`) passes the *target hospital's own* city and ZIP to
`StrictHospitalMatcher.match()` as if they were the source location's. cms-hpt.txt entries carry no city, so the
"same city/ZIP" condition always holds for the hospital being tested, and direct-file matching reduces to
name tokens + state. Because the rebuild re-runs the same check, the validators can't catch it.

Exposure: 22 of the 230 direct (CCN, location-name) pairs (261 rows) have a location name that more than one
hospital in the state would accept. Confirmed wrong:

| Shown on | Actually the prices of | Rows |
|---|---|---|
| 050069 Providence St. Joseph Hospital, **Orange** CA | Providence St Joseph Hospital **Eureka** (norcal file) | 24 |
| 050235 Providence Saint Joseph Medical Ctr, **Burbank** CA | Providence St Joseph Hospital **Eureka** | 24 |
| 060118 St Anthony **Summit** Medical Center, Frisco CO | St. Anthony Hospital, **Lakewood** (060015) | 24 |
| 230165 Henry Ford Health **St John**, Detroit MI (Trilliant path) | Henry Ford **Grosse Pointe** (230089) | 24 |
| 043301 Arkansas Children's **Northwest**, Springdale | Arkansas Children's Hospital, Little Rock | 9 |
| 043300 Arkansas Children's Hospital, Little Rock | Arkansas Children's **Northwest** | 3 |
| 041324 CHI St Vincent **Morrilton** AR | CHI St Vincent Infirmary, Little Rock | 4 |
| 050327 Loma Linda University Medical Center | Loma Linda **Murrieta** | 2 |

The Henry Ford row came through the Trilliant matcher (`name-subset+city`), not the direct one. CMS still lists Grosse
Pointe as "BEAUMONT HOSPITAL - GROSSE POINTE", so the subset rule fell through to St John.

**The correct files are already extracted.** `data/mrf/extracts/` holds the correct file for each of these
hospitals (Orange `050069-76a6ef70e52c`, Burbank `050235-80789dce2638`, Summit `060118-30db2acdcc8b`,
Morrilton `041324-98f021a7e2be`, both Arkansas Children's files). The wrong file won the per-procedure dedupe
(newer vintage or more lines). If the matcher is fixed, `python etl/ingest_mrf_prices.py --offline` should restore
the correct prices without downloading anything. The Providence CCNs each had **four** Providence St Joseph files
attached, including a Washington one.

The other ambiguous pairs look right in fact: the cms-hpt.txt comes from the hospital's own site, and the name matches
that site's hospital. Examples are Arkansas Heart, Cedars-Sinai, North Alabama, Good Samaritan San Jose, East Alabama
and Intermountain St Mary's. They are still unproven by the matcher.

Suggested fix: match direct files on CCN, on the EIN/NPI in the MRF filename, or on the location's own address, and
never on the target's city. Add a test that fails when one `mrfUrl` feeds more than one CCN (except declared
multi-campus licences), or when a location name contains a different CMS city in the same state (Eureka, Murrieta).

## 2. High: "cash price" is often the full chargemaster charge

- 340 of 1,959 rows with both a cash price and a gross charge have **cash = gross**, and 382 have cash ≥ 90% of gross
  (73 hospitals). The figures are published, but users see the undiscounted list price labelled as a cash price.
  This also drives "cash > 3× negotiated median" in 812 rows.
- In some rows the cash median is a single component line rather than the procedure. NorthBay (050367) knee replacement
  has cash median $3,947 (= that line's gross; the cash range runs to $48,061; floor $3,935) against $15,465 negotiated.
  Its hip replacement has the same problem at $3,951. USA Health Providence cholecystectomy has cash $1,854 against
  $6,004 negotiated.
- Valley View (030117) knee arthroscopy has cash $38,046 (gross $63,410, negotiated $8,446), which is more than its
  own knee replacement.

## 3. High: prices for services the hospital almost certainly doesn't provide

Chargemaster and payer-contract lines are published for every code, whether the hospital performs it or not.
- Children's hospitals: C-section or vaginal delivery at Nemours Delaware ($95,699 / $74,982, cash = gross), CHOC
  ($1,935 for both), Phoenix Children's and Children's Colorado. CABG at Phoenix Children's, CHOC and Children's
  Colorado. Knee/hip/shoulder replacement at Phoenix Children's (all $16,210), Rady, Valley Children's ($4,345 for
  both) and USA Health Children's & Women's. Packard and USA Health C&W do have obstetrics; the others mostly don't.
- Critical access hospitals: 51 rows for CABG, lumbar fusion or shoulder replacement. Examples are Wamego Health
  Center (CABG $18,664) and Baptist Yazoo/Calhoun/Attala (identical CABG $32,074).
- Sharp Coronado (a small community hospital) shows CABG $351,112, identical to Sharp Memorial and Sharp Chula Vista.

Options: block by hospital type and procedure (as is already done for psychiatric, long-term and rural emergency
hospitals), or flag rows "listed in the price file; the hospital may not perform this".

## 4. Medium: the docs/ PriceOS browser mixes price types in one statistic

`etl/build_browser_data.py` puts cash and negotiated values into one per-procedure median, mean and histogram. The
row-level `price_type` is shown, but cash prices run far above negotiated ones: brain/lumbar/knee MRI about 6×, CT
abdomen 6.2×, cardiac cath 3×, chest X-ray 3.2×. So the summary statistic depends on the mix of hospitals. The Next
app does not have this problem.

## 5. Medium: thin negotiated evidence

- 232 negotiated medians come from one payer/plan.
- 120 rows have a negotiated high/low spread over 20×.
- Very low imaging prices at small hospitals (WTH Milan/Camden/Bolivar MRI $215 and CT $201; Andalusia $212) are
  plausible, but each rests on one line.

## 6. Coverage

4,379 displayed rows covering 314 of 5,432 hospitals (5.8%) in 33 states. CA alone has 95 of those hospitals.
2,076 rows have a cash price and 4,213 have a negotiated rate. 15 displayed rows are stale (over 18 months old) and
labelled as such. The extracts branch holds 415 files; the price files were built from 348.

## 7. Hospital and quality data (lower severity)

- Quality data comes from a single CMS release dated 2026-07-09; a newer release is probably available.
- `hcahpsSummary` is null for all 5,432 hospitals. `safetyRating` is a computed 1–5 proxy (not displayed).
  `readmissionRate` and `mortalityRate` are "% of measures worse than U.S.", and the UI labels them correctly.
- 34 hospitals have no coordinates. One priced hospital, **260141**, has none, so it never appears in a search.
- 12 hospitals are more than 25 miles from their ZIP centroid. Fairbanks Memorial is 184 miles away despite an
  "exact" geocode, so check its coordinates. CMS ZIPs look wrong for Hazel Hawkins (95032 vs Hollister) and
  Carle Proctor (61354 vs Peoria).

Audit scripts (scratchpad, not durable): `audit_hc.py`, `audit_hc2.py`, `audit_match.py` in
`C:\Users\matth\AppData\Local\Temp\claude\s\281258050436\scratchpad\`.
