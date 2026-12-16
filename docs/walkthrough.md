# Project Walkthrough: Property CAT Portfolio Risk

All data is synthetic. The model is a simplified, RMS-style teaching model, not Moody's RMS.

## Model structure

A simplified catastrophe loss model with four parts. It is not Moody's RMS.

```text
Hazard → Exposure → Vulnerability → Financial → AAL / EP curves → Reinsurance
```

### 1. Hazard: how strong, and where

| Peril | Events | Total annual rate | Footprint radius |
|---|---:|---:|---|
| Hurricane | 260 | 0.75 | 90–260 km |
| Earthquake | 180 | 0.032 | 90–420 km |
| Wildfire | 320 | 0.35 | 12–45 km |

`intensity = severity × (1 − (distance / radius)²)`, and zero outside the radius.

### 2. Exposure: what is there

Location, coordinates, construction type, and TIV (building + contents + business interruption).

### 3. Vulnerability: how easily it breaks

| Construction | Hurricane | Earthquake | Wildfire |
|---|---:|---:|---:|
| Wood frame | 0.55 | 0.40 | 0.80 |
| Joisted masonry | 0.40 | 0.80 | 0.55 |
| Masonry noncombustible | 0.28 | 0.55 | 0.35 |
| Reinforced concrete | 0.18 | 0.32 | 0.20 |
| Steel frame | 0.22 | 0.28 | 0.25 |
| Unknown | 0.30 | 0.40 | 0.42 |

`damage ratio = min(1, coefficient × program factor × age factor × intensity^1.5)`

- Program factor: Habitational 1.18, Main Street 0.92, Industrial 0.85, Hospitality 1.00.
- Age factor: built before 1975 = 1.15, from 2002 = 0.85, otherwise 1.00.

These values are assumptions chosen for this project, not calibrated to claims data.

### 4. Financial: what the insurer pays

```text
ground-up = damage ratio × TIV
gross     = min( max(ground-up − deductible% × TIV, 0), limit% × TIV )
```

### Outputs

- **AAL:** sum over events of annual rate × loss.
- **EP curves:** sample 10,000 years with random event counts and loss uncertainty, then rank them.
- **Reinsurance:** apply the two excess-of-loss layers to each event's portfolio loss.

## Step 1. Build the data

**Method:** `scripts/generate_data.py (seed 42) → 16 TSV files (data/, model_data/, outputs/tables/) → SQLite`. The flow is account → policy → location → model loss → reinsurance.

**Result:** 1,500 policies, 5,267 location records, 760 stochastic events, 10,000 simulated years. Planted problems: unknown construction, under-reported values, duplicate records.

**Why:** real insurer exposure data is private. Planting known problems lets you check that the queries find them.

**Impact:** anyone can rebuild the same data. Nothing here is evidence about a real market.

## Step 2. Define the metrics and rules

**Method:** fixed the definitions before analysing.

**Result:**
- AAL: average annual loss, over 10,000 simulated years or from event rate × loss.
- OEP: largest single event in a year. AEP: all events in a year added together.
- 1-in-250: a 0.4% chance in any year.
- Gross: after deductible and limit, before reinsurance.
- Duplicate: same policy, street address and floor area; keep the first received.

**Why:** the same question gives different numbers under different definitions.

**Impact:** reinsurance is read on OEP (per event), and annual volatility on AEP.

## Step 3. Check the exposure data

**Method:** SQL checks by data source (Queries 1–4).

**Result:**

| Check | Finding |
|---|---|
| Unknown construction | 16.0% of records; about 48% for the two spreadsheet sources |
| What the unknowns really are | 64.5% of inspected ones are wood frame |
| Insurance-to-value | two sources report about 70% of verified value |
| Duplicates | 213 records, about $915M of TIV (3.4%) |

**Exposure data quality by source**

| broker_name | feed_type | records | unknown_construction_pct | missing_year_pct | zip_geocode_pct | duplicate_pct | late_pct | building_usd_per_sqft |
|---|---|---|---|---|---|---|---|---|
| Granite Bay Brokers | BORDEREAUX_XLSX | 518 | 48.8 | 21.8 | 11.2 | 11.2 | 6.9 | 158.0 |
| Highline Wholesale | BORDEREAUX_XLSX | 346 | 47.4 | 23.1 | 11.6 | 9.5 | 6.6 | 158.0 |
| Cedar Point Brokerage | PORTAL | 636 | 14.8 | 10.1 | 10.7 | 3.1 | 4.4 | 231.0 |
| Foxhollow Associates | PORTAL | 623 | 12.2 | 7.7 | 10.9 | 5.0 | 5.1 | 234.0 |
| Ironwood Specialty | PORTAL | 394 | 11.2 | 9.6 | 12.9 | 4.1 | 7.1 | 232.0 |
| Bluewater Risk Partners | ACORD_XML | 691 | 10.3 | 7.5 | 8.8 | 3.5 | 6.4 | 233.0 |
| Eastgate E&S | API | 513 | 8.0 | 5.3 | 8.4 | 1.0 | 4.3 | 234.0 |
| Delmar Insurance Services | ACORD_XML | 499 | 7.8 | 7.0 | 11.8 | 2.4 | 6.6 | 235.0 |
| Ashcroft Wholesale | API | 807 | 6.7 | 6.8 | 11.0 | 1.1 | 4.0 | 231.0 |
| Juniper Risk | API | 352 | 6.5 | 5.4 | 8.0 | 1.4 | 3.4 | 235.0 |

**Why:** the model can only price what it is told.

**Impact:** make construction, year built and replacement cost required fields before binding.

## Step 4. Compare the model before and after cleansing

**Method:** ran the same events on two exposure versions, as received and cleansed (Queries 5–6).

**Result:**

| Peril | AAL as received | AAL cleansed | Change |
|---|---:|---:|---:|
| Hurricane | $21.2M | $24.0M | +12.9% |
| Wildfire | $13.7M | $14.9M | +8.8% |
| Earthquake | $5.4M | $5.5M | +0.9% |

Main driver: resolving unknown construction (+$4.5M). Removing duplicates: −$1.2M. Correcting under-reported values: +$0.8M.

![AAL by peril, as received vs cleansed](images/aal_by_peril.png)

**Why:** wood frame is more vulnerable than the unknown-construction curve in wind and fire. In this model the two are identical in earthquake, and the small earthquake changes from de-duplication and inspection roughly offset each other.

**Impact:** pricing should use the cleansed view, with the assumptions written down. Unknowns not inspected are assumed to be wood, which is conservative for wind and fire.

## Step 5. Find what drives the tail

**Method:** built EP curves and split the worst 40 of 10,000 years by peril (Queries 7–9).

**Result:**

| Peril | Share of AAL | Share of 1-in-250 tail |
|---|---:|---:|
| Hurricane | 54.1% | 19.0% |
| Wildfire | 34.1% | 12.9% |
| Earthquake | 11.8% | 68.2% |

![Occurrence EP curve](images/ep_curve.png)

| return_period | oep_as_received | oep_cleansed | aep_as_received | aep_cleansed |
|---|---|---|---|---|
| 10 | 108.8 | 118.8 | 127.7 | 140.7 |
| 25 | 171.6 | 187.8 | 203.5 | 224.1 |
| 50 | 221.0 | 238.0 | 270.0 | 291.6 |
| 100 | 290.1 | 305.6 | 342.1 | 371.1 |
| 250 | 397.3 | 421.1 | 443.8 | 467.4 |
| 500 | 472.3 | 483.0 | 519.1 | 544.3 |
| 1000 | 592.5 | 585.2 | 660.5 | 688.9 |

![AAL share vs tail share](images/aal_vs_tail.png)

**Why:** earthquakes are rare but hit many locations at once.

**Impact:** watch hurricane and wildfire for pricing, and earthquake for reinsurance. The event set is small, so treat very long return periods as rough.

## Step 6. Test the reinsurance tower

**Method:** ran every simulated event through the two cat excess-of-loss layers (Query 10).

**Result:** the tower tops out at $400M. 1-in-250 OEP is $397M as received and $421M cleansed, a gap of about $21M.

**Cat XoL tower**

| exposure_version | layer_name | attach_musd | exhaust_musd | attach_events_per_100yr | exhaust_events_per_100yr | loss_on_line | rate_on_line |
|---|---|---|---|---|---|---|---|
| AS_RECEIVED | Layer 1 | 50.0 | 190.0 | 26.25 | 3.03 | 0.1058 | 0.18 |
| CLEANSED | Layer 1 | 50.0 | 190.0 | 28.64 | 3.91 | 0.1214 | 0.18 |
| AS_RECEIVED | Layer 2 | 190.0 | 400.0 | 3.03 | 0.38 | 0.0116 | 0.08 |
| CLEANSED | Layer 2 | 190.0 | 400.0 | 3.91 | 0.47 | 0.0141 | 0.08 |

**Why:** in this scenario the tower was bought using the uncleansed data.

**Impact:** at renewal, consider adding limit at the top. That needs a price comparison, which this project does not model. It also assumes unlimited reinstatements.

## Step 7. Turn results into underwriting actions

**Method:** compared programs, zones and policies, and ran a mock hurricane landfall (Queries 11–14).

**Result:**

| Question | Finding | Evidence (data) | Recommendation |
|---|---|---|---|
| Habitational vs Main Street | Habitational costs more in both hazard tiers, but half as much overall | AAL per $1,000 TIV, Habitational vs Main Street: high tier 4.03 vs 2.53, low tier 0.62 vs 0.44, overall 1.10 vs 2.26. Share of TIV in high tier: 13.8% vs 86.9% (Query 11) | Compare and price programs within the same hazard tier, not on the portfolio average |
| Accumulation | one Sierra zone has 4% of TIV and 12% of AAL | CA-SIERRA: $1.02B TIV, 4.1% of TIV, 11.8% of AAL (Query 12) | Cap new business in the zone or require a higher rate there |
| Pricing | 88 Habitational policies have modeled AAL above premium | 88 of 594 Habitational policies, against 39 of 538 Main Street. Modeled AAL is 51.3% of Habitational premium (Query 13) | Refer these policies to underwriting before renewal: review rate, deductible and limit |
| Fort Myers landfall | about $783M of TIV within 40 km | 0–40 km: 152 locations, 92 policies, $783M. 40–80 km: $135M. 80–120 km: $31M. This is exposed value, not estimated loss (Query 14) | Give the claims team the affected policy list, starting with the 0–40 km ring |

### 1. Which program is more expensive? (Simpson's paradox)

The measure is loss cost: AAL per $1,000 of TIV (Query 11).

| Program | High-hazard tier | Low-hazard tier | Overall | Share of TIV in high tier |
|---|---:|---:|---:|---:|
| Habitational (apartments) | **4.03** | **0.62** | 1.10 | 13.8% |
| Main Street Commercial (shops, offices, restaurants) | 2.53 | 0.44 | **2.26** | 86.9% |

Habitational is more expensive within each tier but cheaper overall, because most of its value sits in low-hazard zones. A portfolio average measures where a program writes as much as how risky its buildings are.

### 2. Where does the risk accumulate?

**Zone accumulation, top 8**

| zone_code | tiv_busd | tiv_share_pct | aal_share_pct |
|---|---|---|---|
| CA-SIERRA | 1.02 | 4.1 | 11.8 |
| CA-WUI-N | 1.22 | 4.9 | 9.1 |
| FL-SE | 0.92 | 3.7 | 8.9 |
| FL-SW | 0.94 | 3.8 | 7.0 |
| LA-NO | 1.03 | 4.2 | 7.0 |
| TX-HOU | 1.01 | 4.1 | 6.4 |
| SC-CH | 1.46 | 5.9 | 5.8 |
| TX-CC | 1.02 | 4.1 | 5.3 |

CA-SIERRA holds 4.1% of TIV but produces 11.8% of AAL ($5.23M). Allocating each policy's premium to zones by TIV (a calculation outside the 14 queries), it collects 7.5% of premium ($7.97M), so modeled catastrophe loss takes about 66% of premium there against 42% for the whole portfolio. This shows high expected loss per dollar insured. It does not measure how much a single event could take from the zone.

### 3. Which policies are under-priced?

| Program | Policies | Modeled AAL above premium | Catastrophe loss ratio (AAL ÷ premium) |
|---|---:|---:|---:|
| Habitational | 594 | **88** | 51.3% |
| Main Street Commercial | 538 | 39 | 40.8% |

For the policies counted here, premium does not cover even the average annual catastrophe loss, before any other losses or expenses (Query 13). This applies to those policies, not to the whole program.

### 4. A hurricane is coming: what is exposed?

Hypothetical center at Fort Myers, Florida (Query 14).

| Distance from center | Locations | Policies | TIV |
|---|---:|---:|---:|
| 0–40 km | 152 | 92 | $783M |
| 40–80 km | 25 | 21 | $135M |
| 80–120 km | 7 | 7 | $31M |

TIV is the insured value in range, not an estimate of loss. The next step would be to export the affected policy list for the claims team; this query only summarizes by distance.

**Impact:** compare programs within a hazard tier, refer under-priced renewals, and cap new business in the hot zone.

## Step 8. Present and check

**Method:** built a one-page dashboard from the same SQL, then rebuilt the data from scratch.

**Result:** the rebuilt TSV files are identical, the foreign-key and integrity checks pass, and the dashboard renders.

The dashboard itself is [dashboard.html](../outputs/dashboard.html) (download and open in a browser); its charts and tables appear in Steps 3 to 7 above.

**Why:** a number you cannot reproduce cannot be defended.

**Impact:** ready for a portfolio review discussion. It has not had an independent review, and the loss levels are not calibrated to any vendor model.
