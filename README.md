# Property CAT Exposure & Portfolio Risk

A portfolio review for a fictional San Diego MGA: exposure data quality, AAL and EP curves, reinsurance adequacy, program loss cost and event response. Built with Python, SQL (SQLite) and a self-contained HTML dashboard.

> **All data is synthetic and the model is a simplified teaching model.** The layout imitates the exposure / results split of Moody's RMS (EDM / RDM, ELT, YLT). It does not use RMS software or reproduce RMS methodology, and the loss levels are not calibrated to claims or any vendor model. The patterns in the findings were planted in the data on purpose.

## Findings on the synthetic portfolio
- Cleansing exposure data raises gross AAL by about 10% and 1-in-250 OEP from $397M to $421M, above the $400M top of the cat XoL tower.
- Earthquake is 12% of AAL but 68% of the 1-in-250 tail.
- Habitational has a higher loss cost than Main Street Commercial in both hazard tiers, yet about half its overall loss cost (Simpson's paradox).

## Dashboard
A static capture of `outputs/dashboard.html`.

![CAT portfolio dashboard](docs/images/dashboard.png)

## Model
Hazard → Exposure → Vulnerability → Financial → AAL / EP curves → Reinsurance. Formulas and assumptions are in the [walkthrough](docs/walkthrough.md).

## Repository
| Path | Contents |
|---|---|
| `data/` | Exposure inputs: accounts, policies, locations, inspections, lookup tables |
| `model_data/` | Model assumptions (zones, vulnerability, replacement cost) and the generated event set |
| `model/` | Loss model code and table definitions |
| `scripts/` | Generate data and run the model, export query results, build the dashboard |
| `sql/queries.sql` | 14 analysis queries |
| `outputs/` | Model result tables, query results, dashboard |
| `docs/` | Walkthrough, data model, charts |
| `powerbi/` | Data extract and build notes for Power BI |
| `config.json` | Seed, reference date, portfolio size, simulation years (the SQL hard-codes the reference date) |

## Run
Python 3.10 or later.

```bash
pip install -r requirements.txt
python scripts/generate_data.py
python scripts/export_results.py
python scripts/build_dashboard.py
```
This rewrites `data/`, `outputs/` and the event set; the SQLite database is written to `build/`.
