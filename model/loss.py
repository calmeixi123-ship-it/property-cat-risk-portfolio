"""The loss model: cleansing, hazard footprint, vulnerability, financial terms, simulation and tower."""

from __future__ import annotations

import math
import random

from model.settings import RANDOM_SEED, N_SIM_YEARS, SECONDARY_SIGMA, PERILS, ZONES, VULNERABILITY, REPLACEMENT_COST_PER_SQFT


def money(x: float) -> float:
    return round(x, 2)


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular approximation, adequate at continental US scale."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371.0 * math.hypot(x, y)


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
