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

The analysis queries are in sql/queries.sql.
"""

from __future__ import annotations

import math
import random
from datetime import date
from datetime import timedelta
from pathlib import Path

import polars as pl
from faker import Faker

from sqlalchemy import create_engine
from sqlalchemy import Date
from sqlalchemy import Float
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy import text
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"
DATA_DIR = OUTPUT_DIR / "data"
DATABASE_PATH = OUTPUT_DIR / "insurance_property_cat_risk_medium.sqlite"
FAKER_LOCALE = "en_US"
RANDOM_SEED = 42
# Fixed reference date (exposure snapshot). The SQL uses the same literal.
REFERENCE_DATE = date(2026, 12, 1)

fake = Faker(FAKER_LOCALE)
Faker.seed(RANDOM_SEED)
random.seed(RANDOM_SEED)

# ---------------------------------------------------------------------------
# Business calibration constants
# ---------------------------------------------------------------------------
N_ACCOUNTS = 1500
N_SIM_YEARS = 10_000
# Secondary uncertainty: log standard deviation of an event's portfolio loss around its mean.
SECONDARY_SIGMA = 0.30

PERILS = [(1, "HU", "Hurricane"), (2, "EQ", "Earthquake"), (3, "WF", "Wildfire")]

# (id, code, center lat, center lon, hazard_tier, HU, EQ, WF hazard weights)
# tier is the underwriting zone grouping used for the T4 stratified comparison.
ZONES = [
    (1, "FL-SE", 26.1, -80.3, "HIGH", 1.00, 0.00, 0.00),
    (2, "FL-SW", 26.6, -81.9, "HIGH", 0.90, 0.00, 0.00),
    (3, "FL-TB", 27.9, -82.5, "HIGH", 0.75, 0.00, 0.00),
    (4, "FL-NE", 30.3, -81.6, "LOW", 0.20, 0.00, 0.00),
    (5, "TX-HOU", 29.7, -95.3, "HIGH", 0.65, 0.00, 0.00),
    (6, "TX-CC", 27.8, -97.4, "HIGH", 0.60, 0.00, 0.00),
    (7, "TX-DFW", 32.8, -96.9, "LOW", 0.04, 0.00, 0.05),
    (8, "LA-NO", 30.0, -90.1, "HIGH", 0.75, 0.00, 0.00),
    (9, "NC-CO", 34.2, -77.9, "HIGH", 0.50, 0.00, 0.00),
    (10, "SC-CH", 32.8, -79.9, "HIGH", 0.50, 0.00, 0.00),
    (11, "GA-ATL", 33.7, -84.4, "LOW", 0.05, 0.00, 0.00),
    (12, "CA-LA", 34.1, -118.2, "HIGH", 0.00, 0.90, 0.45),
    (13, "CA-SF", 37.7, -122.3, "HIGH", 0.00, 1.00, 0.20),
    (14, "CA-SD", 32.8, -117.1, "HIGH", 0.00, 0.45, 0.60),
    (15, "CA-WUI-N", 39.7, -121.6, "HIGH", 0.00, 0.15, 1.00),
    (16, "CA-SIERRA", 38.8, -120.6, "HIGH", 0.00, 0.10, 0.95),
    (17, "CA-CV", 36.7, -119.8, "LOW", 0.00, 0.20, 0.10),
    (18, "OR-PDX", 45.5, -122.6, "LOW", 0.00, 0.20, 0.10),
    (19, "WA-SEA", 47.6, -122.3, "LOW", 0.00, 0.35, 0.05),
    (20, "AZ-PHX", 33.4, -112.0, "LOW", 0.00, 0.02, 0.15),
    (21, "CO-FR", 39.7, -105.0, "LOW", 0.00, 0.01, 0.35),
    (22, "NV-LV", 36.2, -115.1, "LOW", 0.00, 0.10, 0.05),
    (23, "IL-CHI", 41.9, -87.6, "LOW", 0.00, 0.01, 0.00),
    (24, "OH-COL", 40.0, -83.0, "LOW", 0.00, 0.00, 0.00),
]

CONSTRUCTIONS = [
    (1, "WOOD", "Wood Frame"),
    (2, "JM", "Joisted Masonry"),
    (3, "MNC", "Masonry Noncombustible"),
    (4, "RC", "Reinforced Concrete"),
    (5, "STEEL", "Steel Frame"),
    (6, "UNK", "Unknown"),
]
# Building damage ratio at full intensity (assumed, not calibrated).
# The UNK row is the average curve applied to unknown construction; it is milder
# than wood for wind and fire, which is the T1 mechanism.
VULNERABILITY = {
    "HU": {1: 0.55, 2: 0.40, 3: 0.28, 4: 0.18, 5: 0.22, 6: 0.30},
    "EQ": {1: 0.40, 2: 0.80, 3: 0.55, 4: 0.32, 5: 0.28, 6: 0.40},
    "WF": {1: 0.80, 2: 0.55, 3: 0.35, 4: 0.20, 5: 0.25, 6: 0.42},
}
# Replacement cost floor (USD / sqft), used when cleansing T2.
REPLACEMENT_COST_PER_SQFT = {1: 185, 2: 205, 3: 225, 4: 270, 5: 250, 6: 190}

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


class Base(DeclarativeBase):
    """ORM base class."""


class Peril(Base):
    """Peril."""

    __tablename__ = "peril"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    peril_code: Mapped[str] = mapped_column(String(2), nullable=False, unique=True)
    peril_name: Mapped[str] = mapped_column(String(20), nullable=False)


class Zone(Base):
    """Accumulation zone (a simplified CRESTA zone)."""

    __tablename__ = "zone"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_code: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    state: Mapped[str] = mapped_column(String(2), nullable=False)
    center_lat: Mapped[float] = mapped_column(Float, nullable=False)
    center_lon: Mapped[float] = mapped_column(Float, nullable=False)
    hazard_tier: Mapped[str] = mapped_column(String(4), nullable=False)


class ConstructionClass(Base):
    """Construction class (ISO fire class style)."""

    __tablename__ = "construction_class"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(8), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(40), nullable=False)


class OccupancyClass(Base):
    """Occupancy."""

    __tablename__ = "occupancy_class"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(8), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(40), nullable=False)


class Program(Base):
    """Program the MGA runs for its carriers."""

    __tablename__ = "program"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    program_code: Mapped[str] = mapped_column(String(4), nullable=False, unique=True)
    program_name: Mapped[str] = mapped_column(String(60), nullable=False)


class Broker(Base):
    """Distribution channel and source of exposure data."""

    __tablename__ = "broker"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    broker_name: Mapped[str] = mapped_column(String(60), nullable=False)
    feed_type: Mapped[str] = mapped_column(String(20), nullable=False)


class Account(Base):
    """Insured business."""

    __tablename__ = "account"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    program_id: Mapped[int] = mapped_column(ForeignKey("program.id"), nullable=False)
    broker_id: Mapped[int] = mapped_column(ForeignKey("broker.id"), nullable=False)


class Policy(Base):
    """In-force policy, one per account."""

    __tablename__ = "policy"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id"), nullable=False, unique=True)
    inception_date: Mapped[date] = mapped_column(Date, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    deductible_pct: Mapped[float] = mapped_column(Float, nullable=False)
    limit_pct: Mapped[float] = mapped_column(Float, nullable=False)
    annual_premium: Mapped[float] = mapped_column(Float, nullable=False)


class Location(Base):
    """Risk location, stored as received (duplicates and gaps included)."""

    __tablename__ = "location"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("policy.id"), nullable=False)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id"), nullable=False)
    occupancy_id: Mapped[int] = mapped_column(ForeignKey("occupancy_class.id"), nullable=False)
    construction_id: Mapped[int] = mapped_column(ForeignKey("construction_class.id"), nullable=False)
    street_address: Mapped[str] = mapped_column(String(120), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geocode_level: Mapped[str] = mapped_column(String(12), nullable=False)
    year_built: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stories: Mapped[int] = mapped_column(Integer, nullable=False)
    floor_area_sqft: Mapped[int] = mapped_column(Integer, nullable=False)
    building_value: Mapped[float] = mapped_column(Float, nullable=False)
    contents_value: Mapped[float] = mapped_column(Float, nullable=False)
    bi_value: Mapped[float] = mapped_column(Float, nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    received_date: Mapped[date] = mapped_column(Date, nullable=False)


class LocationInspection(Base):
    """Field inspection results, for a subset of locations."""

    __tablename__ = "location_inspection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), nullable=False, unique=True)
    verified_construction_id: Mapped[int] = mapped_column(ForeignKey("construction_class.id"), nullable=False)
    verified_building_value: Mapped[float] = mapped_column(Float, nullable=False)
    inspection_date: Mapped[date] = mapped_column(Date, nullable=False)


class CatEvent(Base):
    """Stochastic event set."""

    __tablename__ = "cat_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    peril_id: Mapped[int] = mapped_column(ForeignKey("peril.id"), nullable=False)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zone.id"), nullable=False)
    event_name: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[float] = mapped_column(Float, nullable=False)
    radius_km: Mapped[float] = mapped_column(Float, nullable=False)
    annual_rate: Mapped[float] = mapped_column(Float, nullable=False)


class ModelAnalysis(Base):
    """One model run (RDM analysis)."""

    __tablename__ = "model_analysis"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_name: Mapped[str] = mapped_column(String(60), nullable=False)
    exposure_version: Mapped[str] = mapped_column(String(12), nullable=False, unique=True)
    model_version: Mapped[str] = mapped_column(String(30), nullable=False)
    run_date: Mapped[date] = mapped_column(Date, nullable=False)


class LocationAal(Base):
    """Average annual loss by location and peril (ground-up and gross)."""

    __tablename__ = "location_aal"
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"), primary_key=True)
    peril_id: Mapped[int] = mapped_column(ForeignKey("peril.id"), primary_key=True)
    modeled_tiv: Mapped[float] = mapped_column(Float, nullable=False)
    aal_ground_up: Mapped[float] = mapped_column(Float, nullable=False)
    aal_gross: Mapped[float] = mapped_column(Float, nullable=False)


class EventLoss(Base):
    """ELT: mean gross loss by event and program."""

    __tablename__ = "event_loss"
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("cat_event.id"), primary_key=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("program.id"), primary_key=True)
    mean_loss_gross: Mapped[float] = mapped_column(Float, nullable=False)


class YearLoss(Base):
    """YLT: portfolio gross loss for each event occurrence in each simulated year."""

    __tablename__ = "year_loss"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("model_analysis.id"), nullable=False)
    sim_year: Mapped[int] = mapped_column(Integer, nullable=False)
    event_id: Mapped[int] = mapped_column(ForeignKey("cat_event.id"), nullable=False)
    loss_gross: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (Index("ix_year_loss_analysis_year", "analysis_id", "sim_year"),)


class ReinsuranceLayer(Base):
    """Current cat XoL layers (per event)."""

    __tablename__ = "reinsurance_layer"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    layer_name: Mapped[str] = mapped_column(String(20), nullable=False)
    attachment: Mapped[float] = mapped_column(Float, nullable=False)
    layer_limit: Mapped[float] = mapped_column(Float, nullable=False)
    rate_on_line: Mapped[float] = mapped_column(Float, nullable=False)


def money(x: float) -> float:
    return round(x, 2)


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular approximation, adequate at continental US scale."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371.0 * math.hypot(x, y)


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


def exposure_view(version: str, locations: list[dict], inspections: list[dict], truth: dict[int, dict]) -> list[dict]:
    """The exposure seen by each analysis version.

    AS_RECEIVED is used as is. CLEANSED de-duplicates, fills construction from inspections
    or a conservative assumption, and floors building values. It only uses stored data.
    """
    inspected = {r["location_id"]: r for r in inspections}
    seen: set[tuple] = set()
    view = []
    for row in locations:
        con, building = row["construction_id"], row["building_value"]
        if version == "CLEANSED":
            key = (row["policy_id"], row["street_address"], row["floor_area_sqft"])
            if key in seen:
                continue
            seen.add(key)
            check = inspected.get(row["id"])
            if check:
                con, building = check["verified_construction_id"], check["verified_building_value"]
            else:
                if con == 6:
                    con = 1  # Conservative assumption: unknown is treated as wood.
                building = max(building, row["floor_area_sqft"] * REPLACEMENT_COST_PER_SQFT[con])
        ratio = building / row["building_value"]
        tiv = building + (row["contents_value"] + row["bi_value"]) * ratio
        view.append({"row": row, "construction": con, "tiv": tiv, "factor": truth[row["id"]]["vuln_factor"], "program_id": truth[row["id"]]["program_id"]})
    return view


def run_model(analysis_id: int, view: list[dict], events: list[dict], policies: list[dict]):
    """Hazard decay x vulnerability x TIV, then policy deductible and limit."""
    peril_code = {p[0]: p[1] for p in PERILS}
    zone_weight = {z[0]: {1: z[5], 2: z[6], 3: z[7]} for z in ZONES}
    policy = {p["id"]: p for p in policies}
    by_zone: dict[int, list[dict]] = {}
    for item in view:
        by_zone.setdefault(item["row"]["zone_id"], []).append(item)
    zone_pos = {z[0]: (z[2], z[3]) for z in ZONES}
    loc_aal: dict[tuple[int, int], list[float]] = {}
    elt: dict[tuple[int, int], float] = {}
    for ev in events:
        pid = ev["peril_id"]
        vuln = VULNERABILITY[peril_code[pid]]
        clat, clon = zone_pos[ev["zone_id"]]
        for zid, items in by_zone.items():
            # Skip the whole zone if its centre is beyond the event radius plus scatter.
            if zone_weight[zid][pid] == 0 or km_between(clat, clon, *zone_pos[zid]) > ev["radius_km"] + 90:
                continue
            for item in items:
                row = item["row"]
                dist = km_between(clat, clon, row["latitude"], row["longitude"])
                if dist >= ev["radius_km"]:
                    continue
                intensity = ev["severity"] * (1 - (dist / ev["radius_km"]) ** 2)
                damage = min(1.0, vuln[item["construction"]] * item["factor"] * intensity**1.5)
                ground_up = damage * item["tiv"]
                pol = policy[row["policy_id"]]
                gross = min(max(ground_up - pol["deductible_pct"] * item["tiv"], 0.0), pol["limit_pct"] * item["tiv"])
                agg = loc_aal.setdefault((row["id"], pid), [item["tiv"], 0.0, 0.0])
                agg[1] += ev["annual_rate"] * ground_up
                agg[2] += ev["annual_rate"] * gross
                if gross > 0:
                    key = (ev["id"], item["program_id"])
                    elt[key] = elt.get(key, 0.0) + gross
    aal_rows = [
        {"analysis_id": analysis_id, "location_id": k[0], "peril_id": k[1], "modeled_tiv": money(v[0]), "aal_ground_up": money(v[1]), "aal_gross": money(v[2])}
        for k, v in sorted(loc_aal.items())
    ]
    elt_rows = [
        {"analysis_id": analysis_id, "event_id": k[0], "program_id": k[1], "mean_loss_gross": money(v)}
        for k, v in sorted(elt.items())
    ]
    return aal_rows, elt_rows


def simulate_occurrences(events: list[dict]) -> list[tuple[int, int, float]]:
    """Poisson sample of (sim_year, event_id, secondary multiplier), shared by both analyses."""
    rng = random.Random(RANDOM_SEED + 1)
    total = sum(e["annual_rate"] for e in events)
    ids = [e["id"] for e in events]
    weights = [e["annual_rate"] for e in events]
    threshold = math.exp(-total)
    out = []
    for year in range(1, N_SIM_YEARS + 1):
        k, p = 0, rng.random()
        while p > threshold:
            k += 1
            p *= rng.random()
        for event_id in rng.choices(ids, weights=weights, k=k):
            out.append((year, event_id, rng.lognormvariate(-SECONDARY_SIGMA**2 / 2, SECONDARY_SIGMA)))
    return out


def gen_year_loss(occurrences: list, elt_rows: list[dict]) -> list[dict]:
    total: dict[tuple[int, int], float] = {}
    for r in elt_rows:
        key = (r["analysis_id"], r["event_id"])
        total[key] = total.get(key, 0.0) + r["mean_loss_gross"]
    rows = []
    for analysis_id in (1, 2):
        for year, event_id, mult in occurrences:
            loss = total.get((analysis_id, event_id), 0.0) * mult
            if loss > 0:
                rows.append({"id": len(rows) + 1, "analysis_id": analysis_id, "sim_year": year, "event_id": event_id, "loss_gross": money(loss)})
    return rows


def gen_reinsurance(year_loss: list[dict]) -> list[dict]:
    """The tower was bought to the 1-in-250 OEP of the raw data, rounded up to $5M."""
    peak = [0.0] * N_SIM_YEARS
    for r in year_loss:
        if r["analysis_id"] == 1:
            i = r["sim_year"] - 1
            peak[i] = max(peak[i], r["loss_gross"])
    oep250 = sorted(peak, reverse=True)[N_SIM_YEARS // 250 - 1]
    step = 5_000_000
    exhaust = math.ceil(oep250 / step) * step
    retention = max(step, round(exhaust * 0.12 / step) * step)
    mid = retention + round((exhaust - retention) * 0.4 / step) * step
    return [
        {"id": 1, "layer_name": "Layer 1", "attachment": float(retention), "layer_limit": float(mid - retention), "rate_on_line": 0.18},
        {"id": 2, "layer_name": "Layer 2", "attachment": float(mid), "layer_limit": float(exhaust - mid), "rate_on_line": 0.08},
    ]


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
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for f in DATA_DIR.glob("*.tsv"):
        f.unlink()
    for name, _, rows in tables:
        pl.DataFrame(rows, infer_schema_length=None).write_csv(DATA_DIR / f"{name}.tsv", separator="\t")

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
