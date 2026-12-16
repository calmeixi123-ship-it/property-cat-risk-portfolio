"""Run settings from config.json and model assumptions from model_data/."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(name: str) -> list[dict]:
    with open(ROOT / "model_data" / name, newline="") as f:
        return list(csv.DictReader(f))


_config = json.loads((ROOT / "config.json").read_text())
RANDOM_SEED = _config["random_seed"]
REFERENCE_DATE = date.fromisoformat(_config["reference_date"])
N_ACCOUNTS = _config["n_accounts"]
N_SIM_YEARS = _config["n_sim_years"]
# Secondary uncertainty: log standard deviation of an event's portfolio loss around its mean.
SECONDARY_SIGMA = _config["secondary_sigma"]

PERILS = [(1, "HU", "Hurricane"), (2, "EQ", "Earthquake"), (3, "WF", "Wildfire")]

CONSTRUCTIONS = [
    (1, "WOOD", "Wood Frame"),
    (2, "JM", "Joisted Masonry"),
    (3, "MNC", "Masonry Noncombustible"),
    (4, "RC", "Reinforced Concrete"),
    (5, "STEEL", "Steel Frame"),
    (6, "UNK", "Unknown"),
]

# (id, code, center lat, center lon, hazard_tier, HU, EQ, WF hazard weights)
ZONES = [
    (int(r["id"]), r["zone_code"], float(r["center_lat"]), float(r["center_lon"]), r["hazard_tier"],
     float(r["hu_weight"]), float(r["eq_weight"]), float(r["wf_weight"]))
    for r in _read("zones.csv")
]
# Building damage ratio at full intensity (assumed, not calibrated).
VULNERABILITY = {
    peril: {int(r["construction_id"]): float(r[peril]) for r in _read("vulnerability.csv")}
    for peril in ("HU", "EQ", "WF")
}
# Replacement cost floor (USD / sqft), used when cleansing.
REPLACEMENT_COST_PER_SQFT = {int(r["construction_id"]): int(r["usd_per_sqft"]) for r in _read("replacement_cost.csv")}
