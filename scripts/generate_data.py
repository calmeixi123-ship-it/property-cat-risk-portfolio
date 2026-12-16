"""
Synthetic data generator for a property catastrophe (CAT) portfolio
Complexity: medium
Use case: business analysis (primary), data engineering (secondary)

Background:
Harborline Specialty Programs is a fictional San Diego MGA writing four property
programs for its carriers. The data is an in-force book of about 6,000 risk locations
plus model output laid out like Moody's RMS EDM (exposure) and RDM (results):
event set, ELT, YLT, location AAL. It is not RMS output and does not reproduce RMS
methodology; hazard and vulnerability are deliberately simplified.

Questions it supports:
1. How far do raw exposure data problems bias the model results?
2. Which peril drives expected loss, and which drives tail capital?
3. Is the current cat XoL tower sufficient?
4. Which program has the higher risk cost per unit of exposure?

Deliberately planted patterns:
- T1 Unknown construction: about 16% of locations; inspections show about 65% are wood
- T2 Under-reported values: two bordereaux sources report about 30% less building value per sqft
- T3 Mean vs tail: the peril with the largest AAL is not the largest in the 1-in-250 tail
- T4 Simpson's paradox: HAB is cheaper than MSC overall but dearer within every hazard tier
- T5 Duplicate submissions: about 4% of location records are sent twice

The analysis queries are in sql/queries.sql. The loss model is in model/.
"""

from __future__ import annotations

import math
import random
import sys
from datetime import timedelta
from pathlib import Path

import polars as pl
from faker import Faker
from sqlalchemy import create_engine
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model.loss import money, exposure_view, run_model, simulate_occurrences, gen_year_loss, gen_reinsurance
from model.schema import Base, Peril, Zone, ConstructionClass, OccupancyClass, Program, Broker, Account, Policy, Location, LocationInspection, CatEvent, ModelAnalysis, LocationAal, EventLoss, YearLoss, ReinsuranceLayer
from model.settings import RANDOM_SEED, REFERENCE_DATE, N_ACCOUNTS, PERILS, CONSTRUCTIONS, ZONES, REPLACEMENT_COST_PER_SQFT

DATA_DIR = ROOT / "data"
MODEL_DATA_DIR = ROOT / "model_data"
RESULT_DIR = ROOT / "outputs" / "tables"
DATABASE_PATH = ROOT / "build" / "insurance_property_cat_risk_medium.sqlite"

fake = Faker("en_US")
Faker.seed(RANDOM_SEED)
random.seed(RANDOM_SEED)

OCCUPANCIES = [
    (1, "APT", "Apartment / Condo"),
    (2, "OFF", "Office"),
    (3, "RET", "Retail"),
    (4, "RST", "Restaurant"),
    (5, "WHS", "Warehouse"),
    (6, "HOT", "Hotel / Motel"),
]

# program: (id, code, name, account share, low-tier share, year-built shift, vulnerability factor, rate multiplier)
# T4: HAB is mostly written in LOW tier but is older and more vulnerable.
PROGRAMS = [
    (1, "HAB", "Habitational Select", 0.40, 0.86, -8, 1.18, 1.00),
    (2, "MSC", "Main Street Commercial", 0.35, 0.12, 8, 0.92, 1.05),
    (3, "IND", "Industrial & Warehouse", 0.13, 0.45, 0, 0.85, 1.10),
    (4, "HOS", "Hospitality Property", 0.12, 0.35, 0, 1.00, 1.00),
]

# Brokers are also the exposure data sources: (id, name, feed_type, account weight)
BROKERS = [
    (1, "Ashcroft Wholesale", "API", 0.14),
    (2, "Bluewater Risk Partners", "ACORD_XML", 0.13),
    (3, "Cedar Point Brokerage", "PORTAL", 0.12),
    (4, "Delmar Insurance Services", "ACORD_XML", 0.11),
    (5, "Eastgate E&S", "API", 0.10),
    (6, "Foxhollow Associates", "PORTAL", 0.10),
    (7, "Granite Bay Brokers", "BORDEREAUX_XLSX", 0.09),
    (8, "Highline Wholesale", "BORDEREAUX_XLSX", 0.08),
    (9, "Ironwood Specialty", "PORTAL", 0.07),
    (10, "Juniper Risk", "API", 0.06),
]
# T2: these two sources carry forward old values, so building values run low.
UNDERVALUE_BROKERS = {7, 8}
UNDERVALUE_FACTOR = 0.70
# T1: bordereaux sources have far more unknown construction, about 16% overall.
UNKNOWN_CONSTRUCTION_RATE = {"BORDEREAUX_XLSX": 0.50, "PORTAL": 0.14, "ACORD_XML": 0.10, "API": 0.08}
UNKNOWN_TRUE_WOOD_SHARE = 0.65
# T5: share of resent records, about 4%.
DUPLICATE_RATE = {"BORDEREAUX_XLSX": 0.10, "PORTAL": 0.04, "ACORD_XML": 0.03, "API": 0.015}
# Inspection coverage. Unknown-construction locations are inspected first.
VERIFY_RATE_UNKNOWN = 0.45
VERIFY_RATE_KNOWN = 0.12

GEOCODE_LEVELS = ["ROOFTOP", "STREET", "ZIP_CENTROID"]
GEOCODE_WEIGHTS = [0.72, 0.18, 0.10]


def gen_reference() -> dict[str, list[dict]]:
    """Dimension tables."""
    return {
        "peril": [{"id": i, "peril_code": c, "peril_name": n} for i, c, n in PERILS],
        "zone": [
            {"id": z[0], "zone_code": z[1], "state": z[1][:2], "center_lat": z[2], "center_lon": z[3], "hazard_tier": z[4]}
            for z in ZONES
        ],
        "construction_class": [{"id": i, "code": c, "description": d} for i, c, d in CONSTRUCTIONS],
        "occupancy_class": [{"id": i, "code": c, "description": d} for i, c, d in OCCUPANCIES],
        "program": [{"id": p[0], "program_code": p[1], "program_name": p[2]} for p in PROGRAMS],
        "broker": [{"id": b[0], "broker_name": b[1], "feed_type": b[2]} for b in BROKERS],
    }


def gen_exposure() -> tuple[list[dict], list[dict], list[dict], list[dict], dict[int, dict]]:
    """Account, policy, location, inspection, plus each location's hidden true values (not stored)."""
    accounts, policies, locations, inspections = [], [], [], []
    truth: dict[int, dict] = {}
    low = [z for z in ZONES if z[4] == "LOW"]
    high = [z for z in ZONES if z[4] == "HIGH"]
    feed = {b[0]: b[2] for b in BROKERS}
    occupancy_by_program = {1: ([1], [1]), 2: ([2, 3, 4], [0.4, 0.4, 0.2]), 3: ([5], [1]), 4: ([6, 4], [0.8, 0.2])}
    loc_id = 0
    for acc_id in range(1, N_ACCOUNTS + 1):
        program = random.choices(PROGRAMS, weights=[p[3] for p in PROGRAMS])[0]
        broker_id = random.choices([b[0] for b in BROKERS], weights=[b[3] for b in BROKERS])[0]
        accounts.append({"id": acc_id, "account_name": fake.company(), "program_id": program[0], "broker_id": broker_id})
        inception = REFERENCE_DATE - timedelta(days=random.randint(1, 364))
        pool = low if random.random() < program[4] else high
        # An account's locations cluster within one state.
        home = random.choice(pool)
        same_state = [z for z in pool if z[1][:2] == home[1][:2]]
        deductible = random.choices([0.01, 0.02, 0.05], weights=[0.3, 0.5, 0.2])[0]
        limit_pct = random.choices([0.6, 0.8, 1.0], weights=[0.15, 0.25, 0.6])[0]
        account_tiv = 0.0
        account_rate = 0.0
        originals = []
        for _ in range(random.choices([1, 2, 3, 4, 6, 10], weights=[22, 22, 20, 15, 14, 7])[0]):
            loc_id += 1
            zone = random.choice(same_state)
            occupancy = random.choices(*occupancy_by_program[program[0]])[0]
            if program[0] == 3:
                true_con = random.choices([1, 2, 3, 4, 5], weights=[8, 20, 30, 10, 32])[0]
            elif program[0] == 1:
                true_con = random.choices([1, 2, 3, 4, 5], weights=[62, 20, 9, 7, 2])[0]
            else:
                true_con = random.choices([1, 2, 3, 4, 5], weights=[40, 27, 18, 9, 6])[0]
            unknown = random.random() < UNKNOWN_CONSTRUCTION_RATE[feed[broker_id]]
            if unknown:
                true_con = 1 if random.random() < UNKNOWN_TRUE_WOOD_SHARE else random.choice([2, 3])
            sqft = int(random.lognormvariate(math.log(14_000), 0.6))
            true_value = sqft * REPLACEMENT_COST_PER_SQFT[true_con] * random.uniform(1.0, 1.25)
            factor = UNDERVALUE_FACTOR if broker_id in UNDERVALUE_BROKERS else 1.0
            building = money(true_value * factor * random.uniform(0.97, 1.03))
            year = min(2025, max(1920, int(random.gauss(1984 + program[5], 17))))
            received = inception + timedelta(days=random.randint(-30, 10))
            if random.random() < 0.05:
                # A little late data: the SOV arrives long after the policy incepts.
                received = min(REFERENCE_DATE, inception + timedelta(days=random.randint(60, 150)))
            row = {
                "id": loc_id,
                "policy_id": acc_id,
                "zone_id": zone[0],
                "occupancy_id": occupancy,
                "construction_id": 6 if unknown else true_con,
                "street_address": f"{fake.building_number()} {fake.street_name()}",
                "latitude": round(zone[2] + random.gauss(0, 0.18), 5),
                "longitude": round(zone[3] + random.gauss(0, 0.18), 5),
                "geocode_level": random.choices(GEOCODE_LEVELS, weights=GEOCODE_WEIGHTS)[0],
                "year_built": None if random.random() < (0.45 if unknown else 0.04) else year,
                "stories": random.choices([1, 2, 3, 4, 8], weights=[30, 35, 20, 10, 5])[0],
                "floor_area_sqft": sqft,
                "building_value": building,
                "contents_value": money(building * random.uniform(0.15, 0.35)),
                "bi_value": money(building * random.uniform(0.05, 0.20)),
                "effective_date": inception,
                "received_date": received,
            }
            locations.append(row)
            originals.append(row)
            age_factor = 1.15 if year < 1975 else (0.85 if year >= 2002 else 1.0)
            truth[loc_id] = {
                "construction": true_con,
                "building": true_value,
                "vuln_factor": program[6] * age_factor,
                "program_id": program[0],
                "duplicate_of": None,
            }
            tiv = building + row["contents_value"] + row["bi_value"]
            account_tiv += tiv
            account_rate += tiv * (0.0012 + 0.0075 * max(zone[5], zone[6], zone[7]) ** 2)
        for original in originals:
            if random.random() < DUPLICATE_RATE[feed[broker_id]]:
                loc_id += 1
                resent = min(REFERENCE_DATE, original["received_date"] + timedelta(days=random.randint(3, 45)))
                locations.append({**original, "id": loc_id, "received_date": resent})
                truth[loc_id] = {**truth[original["id"]], "duplicate_of": original["id"]}
        # Premium comes from the zone technical rate, with underwriter negotiation noise.
        policies.append(
            {
                "id": acc_id,
                "account_id": acc_id,
                "inception_date": inception,
                "expiry_date": inception + timedelta(days=365),
                "deductible_pct": deductible,
                "limit_pct": limit_pct,
                "annual_premium": money(account_rate * program[7] * random.lognormvariate(0, 0.25)),
            }
        )
    for row in locations:
        t = truth[row["id"]]
        if t["duplicate_of"] is not None:
            continue
        rate = VERIFY_RATE_UNKNOWN if row["construction_id"] == 6 else VERIFY_RATE_KNOWN
        if random.random() < rate:
            inspections.append(
                {
                    "id": len(inspections) + 1,
                    "location_id": row["id"],
                    "verified_construction_id": t["construction"],
                    "verified_building_value": money(t["building"]),
                    "inspection_date": REFERENCE_DATE - timedelta(days=random.randint(5, 540)),
                }
            )
    return accounts, policies, locations, inspections, truth


def gen_events() -> list[dict]:
    """Event set. severity is 0-1; stronger events are rarer."""
    events: list[dict] = []
    # peril_id, event count, total annual rate, hazard column, radius range km, severity shape
    specs = [
        (1, 260, 0.75, 5, (90, 260), (1.3, 2.6)),
        (2, 180, 0.032, 6, (90, 420), (1.8, 1.4)),
        (3, 320, 0.35, 7, (12, 45), (2.0, 2.0)),
    ]
    for peril_id, count, total_rate, column, radius, shape in specs:
        zones = [z for z in ZONES if z[column] > 0]
        chosen = random.choices(zones, weights=[z[column] for z in zones], k=count)
        severities = [random.betavariate(*shape) for _ in range(count)]
        weights = [(1.05 - s) ** 2 for s in severities]
        scale = total_rate / sum(weights)
        for i, (zone, sev, w) in enumerate(zip(chosen, severities, weights), start=1):
            events.append(
                {
                    "id": len(events) + 1,
                    "peril_id": peril_id,
                    "zone_id": zone[0],
                    "event_name": f"{PERILS[peril_id - 1][1]}-{zone[1]}-{i:03d}",
                    "severity": round(sev, 4),
                    "radius_km": round(radius[0] + (radius[1] - radius[0]) * sev, 1),
                    "annual_rate": round(w * scale, 7),
                }
            )
    return events


def generate() -> list[tuple[str, type, list[dict]]]:
    """Return (tsv name, ORM class, rows) in dependency order."""
    ref = gen_reference()
    accounts, policies, locations, inspections, truth = gen_exposure()
    events = gen_events()
    analyses = [
        {"id": 1, "analysis_name": "In-force 12/01 as received", "exposure_version": "AS_RECEIVED", "model_version": "SIM-CAT 1.0 (RMS-style)", "run_date": REFERENCE_DATE},
        {"id": 2, "analysis_name": "In-force 12/01 cleansed", "exposure_version": "CLEANSED", "model_version": "SIM-CAT 1.0 (RMS-style)", "run_date": REFERENCE_DATE},
    ]
    aal, elt = [], []
    for analysis in analyses:
        a, e = run_model(analysis["id"], exposure_view(analysis["exposure_version"], locations, inspections, truth), events, policies)
        aal += a
        elt += e
    ylt = gen_year_loss(simulate_occurrences(events), elt)
    return [
        ("01_peril", Peril, ref["peril"]),
        ("02_zone", Zone, ref["zone"]),
        ("03_construction_class", ConstructionClass, ref["construction_class"]),
        ("04_occupancy_class", OccupancyClass, ref["occupancy_class"]),
        ("05_program", Program, ref["program"]),
        ("06_broker", Broker, ref["broker"]),
        ("07_account", Account, accounts),
        ("08_policy", Policy, policies),
        ("09_location", Location, locations),
        ("10_location_inspection", LocationInspection, inspections),
        ("11_cat_event", CatEvent, events),
        ("12_model_analysis", ModelAnalysis, analyses),
        ("13_location_aal", LocationAal, aal),
        ("14_event_loss", EventLoss, elt),
        ("15_year_loss", YearLoss, ylt),
        ("16_reinsurance_layer", ReinsuranceLayer, gen_reinsurance(ylt)),
    ]


def main() -> None:
    tables = generate()
    # 01-10 are exposure inputs, 11 is the event set, 12-16 are model results.
    folders = [DATA_DIR] * 10 + [MODEL_DATA_DIR] + [RESULT_DIR] * 5
    for folder in (DATA_DIR, MODEL_DATA_DIR, RESULT_DIR, DATABASE_PATH.parent):
        folder.mkdir(parents=True, exist_ok=True)
    for folder, (name, _, rows) in zip(folders, tables):
        pl.DataFrame(rows, infer_schema_length=None).write_csv(folder / f"{name}.tsv", separator="\t")

    DATABASE_PATH.unlink(missing_ok=True)
    engine = create_engine(f"sqlite:///{DATABASE_PATH}")
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for name, model, rows in tables:
            conn.execute(model.__table__.insert(), rows)
            print(f"{name:28s} {len(rows):>8,}")
        orphans = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
        assert not orphans, f"foreign key orphans: {orphans[:5]}"
    print(f"Created {DATABASE_PATH}")


if __name__ == "__main__":
    main()
