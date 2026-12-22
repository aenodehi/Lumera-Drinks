"""Shallows: the physics of the cooling plant, as small functions with units in their names.

Every constant is read from data/equipment-ratings.xlsx by its item name (never typed here), so a changed rating
changes every result. Other files import this one with importlib (the hyphen keeps the depth-first naming).

Units: kW = kJ/s. A litre rate in L/h times a specific heat per litre in kJ/(L·K) times a temperature change in K
gives kJ/h; dividing by 3600 gives kW. Specific heats here are PER LITRE, so density is never multiplied in again.
The only density used is the glycol's, because its specific heat is given per kg.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RATINGS = ROOT / "data" / "equipment-ratings.xlsx"
S_PER_H = 3600.0

# format names as in the batch log, and their column in the filling file
FORMAT_COLUMNS = {"330 ml glass": "glass_330ml_l", "330 ml can": "can_330ml_l", "500 ml can": "can_500ml_l",
                  "1 l PET": "pet_1l_l", "1.5 l PET": "pet_1_5l_l"}


@dataclass(frozen=True)
class Ratings:
    chillers: int
    chiller_elec_kw_each: float
    chiller_cool_kw_each: float          # at the rating point, 15 °C outdoor air
    capacity_change_pct_per_k: float     # above 15 °C (negative = falls)
    capacity_rating_c: float
    eer_at_35c: float                    # kW cooling per kW electric at 35 °C air
    glycol_flow_m3_h: float              # design flow at the pump duty point
    glycol_density_kg_l: float
    glycol_cp_kj_kg_k: float
    setpoint_before_c: float
    plate_in_c: float
    plate_out_cold_c: float              # glass and can
    plate_out_pet_c: float               # PET (filled warm)
    drink_cp_kj_l_k: float               # per litre
    store_setpoint_c: float
    glass_cp_kj_l_k: float               # per litre, drink + container
    can_cp_kj_l_k: float                 # per litre, drink + container
    store_in_c: float                    # product into the cold store
    store_fans_heaters_kw: float         # rated electrical, released as heat inside the store
    tank_m3: float
    tank_gain_kw_per_k: float            # per K that the tank is below outdoor air
    glycol_pct_per_k_colder: float       # % more chiller electricity per °C colder leaving glycol
    chiller_min_kw: float                # least stable cooling output, both chillers on
    store_formats: tuple[str, ...]       # formats held in the cold store


def _num(text) -> float:
    return float(str(text).replace("about", "").replace(",", "").strip())


@lru_cache(maxsize=1)
def ratings() -> Ratings:
    d = pd.read_excel(RATINGS, "Cooling")
    v = dict(zip(d.Item.str.strip(), d.Value))
    src = dict(zip(d.Item.str.strip(), d.Source.astype(str)))
    # "datasheet, at 15 °C outdoor air": the rating condition is in the Source column
    rating_c = _num(src["Chiller rated cooling capacity, each"].split(" at ")[1].split("°C")[0])
    store_formats = tuple(s.strip() for s in str(v["Cold store holds"]).split(" and "))
    return Ratings(
        chillers=int(_num(v["Chillers (2, air-cooled, glycol)"])),
        chiller_elec_kw_each=_num(v["Chiller rated electrical input, each"]),
        chiller_cool_kw_each=_num(v["Chiller rated cooling capacity, each"]),
        capacity_change_pct_per_k=_num(v["Capacity change with outdoor air"]),
        capacity_rating_c=rating_c,
        eer_at_35c=_num(v["Chiller EER at rating point (35 °C air)"]),
        glycol_flow_m3_h=_num(v["Glycol design flow"]),
        glycol_density_kg_l=_num(v["Glycol density"]),
        glycol_cp_kj_kg_k=_num(v["Glycol specific heat"]),
        setpoint_before_c=_num(v["Glycol supply setpoint"]),
        plate_in_c=_num(v["Plate cooler: product in"]),
        plate_out_cold_c=_num(v["Plate cooler: product out, glass and can"]),
        plate_out_pet_c=_num(v["Plate cooler: product out, PET (filled warm)"]),
        drink_cp_kj_l_k=_num(v["Product specific heat (drink)"]),
        store_setpoint_c=_num(v["Cold store setpoint"]),
        glass_cp_kj_l_k=_num(v["Container heat capacity, 330 ml glass"]),
        can_cp_kj_l_k=_num(v["Container heat capacity, can"]),
        store_in_c=_num(v["Product into cold store"]),
        store_fans_heaters_kw=_num(v["Cold-store fans and door heaters"]),
        tank_m3=_num(v["Glycol store tank (between the chillers and the users)"]),
        tank_gain_kw_per_k=_num(v["Glycol store tank heat gain"]),
        glycol_pct_per_k_colder=_num(v["Chiller input with colder glycol"]),
        chiller_min_kw=_num(v["Chillers, least stable output (both on)"]),
        store_formats=store_formats,
    )


# ---------------------------------------------------------------------------------------------------------------
# Layer 1: thermal demand (kW of cooling)
# ---------------------------------------------------------------------------------------------------------------
def litres_heat_kw(litres_per_h, cp_kj_per_l_k: float, delta_t_k: float):
    """Q [kW] = L/h × c [kJ/(L·K)] × ΔT [K] / 3600. No density: c is already per litre."""
    if delta_t_k < 0:
        raise ValueError("a cooling temperature drop must be >= 0 K")
    return np.asarray(litres_per_h, dtype=float) * cp_kj_per_l_k * delta_t_k / S_PER_H


def plate_target_c(pack_format: str) -> float:
    r = ratings()
    if pack_format not in FORMAT_COLUMNS:
        raise KeyError(f"unknown pack format: {pack_format}")
    return r.plate_out_pet_c if "PET" in pack_format else r.plate_out_cold_c


def plate_heat_kw(litres_per_h, pack_format: str):
    """Plate cooler: the drink alone (no container yet), from plate_in to the format's outlet temperature."""
    r = ratings()
    return litres_heat_kw(litres_per_h, r.drink_cp_kj_l_k, r.plate_in_c - plate_target_c(pack_format))


def store_cp_kj_l_k(pack_format: str) -> float:
    """Drink + container, per litre, for formats held in the cold store; 0 for the others."""
    r = ratings()
    if pack_format not in r.store_formats:
        return 0.0
    return r.glass_cp_kj_l_k if "glass" in pack_format else r.can_cp_kj_l_k


def store_product_heat_kw(litres_per_h, pack_format: str):
    """Heat to take packed product from store_in down to the store setpoint, booked as it is packed.
    500 ml can and PET are not stored cold: 0 kW. Timing is a separate question (see the energy balance)."""
    r = ratings()
    return litres_heat_kw(litres_per_h, store_cp_kj_l_k(pack_format), r.store_in_c - r.store_setpoint_c)


def tank_gain_kw(outdoor_c, tank_c):
    """Heat gain of the insulated glycol tank: the rating is per K that the tank is below OUTDOOR air."""
    r = ratings()
    return r.tank_gain_kw_per_k * np.maximum(0.0, np.asarray(outdoor_c, float) - np.asarray(tank_c, float))


def envelope_gain_kw(ua_kw_per_k: float, surround_c, inside_c):
    """Generic UA × (surround − inside), clipped at 0 (no cooling from the surroundings is credited)."""
    if ua_kw_per_k < 0:
        raise ValueError("UA must be >= 0")
    return ua_kw_per_k * np.maximum(0.0, np.asarray(surround_c, float) - np.asarray(inside_c, float))


def exp_kernel(n_hours: int, tau_h: float) -> np.ndarray:
    """Share of a packed hour's store heat removed in each following hour (0, 1, ...). Sums to 1.
    tau_h = 0 books everything in the hour packed."""
    if tau_h == 0:
        k = np.zeros(n_hours)
        k[0] = 1.0
        return k
    edges = np.arange(n_hours + 1)
    k = np.exp(-edges[:-1] / tau_h) - np.exp(-edges[1:] / tau_h)
    return k / k.sum()


def spread(series: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Spread each hour's value forward in time with a kernel that sums to 1 (energy is kept)."""
    return np.convolve(np.asarray(series, float), kernel)[: len(series)]


# ---------------------------------------------------------------------------------------------------------------
# Glycol, tank and capacity
# ---------------------------------------------------------------------------------------------------------------
def glycol_kw_per_k(flow_m3_h: float | None = None) -> float:
    """Cooling carried per K of return − supply at a given flow: ṁ × cp. The default is the DESIGN flow from the
    pump curve (a reference), not a measured flow: no flow meter exists in the data (A7)."""
    r = ratings()
    flow = r.glycol_flow_m3_h if flow_m3_h is None else flow_m3_h
    return flow * 1000 * r.glycol_density_kg_l * r.glycol_cp_kj_kg_k / S_PER_H


def tank_storage_kwh_per_k() -> float:
    """Thermal storage of the glycol tank: volume × density × cp, in kWh per K."""
    r = ratings()
    return r.tank_m3 * 1000 * r.glycol_density_kg_l * r.glycol_cp_kj_kg_k / S_PER_H


def capacity_kw(outdoor_c):
    """Available cooling, both chillers: rated at 15 °C, falling 1 % of rated per K above it (datasheet curve).
    Not raised below 15 °C. The datasheet gives no upper limit of validity; we only use it up to 40 °C."""
    r = ratings()
    t = np.asarray(outdoor_c, float)
    if np.nanmax(t, initial=-np.inf) > 40:
        raise ValueError("capacity curve used beyond 40 °C, outside the range we accept for it")
    rated = r.chillers * r.chiller_cool_kw_each
    return rated * (1 + r.capacity_change_pct_per_k / 100 * np.maximum(0.0, t - r.capacity_rating_c))


def reference_eer_at_35c() -> float:
    """EER at 35 °C outdoor air only (datasheet). Not comparable with the 135 kW nameplate input, whose rating
    condition is not stated (A23): never use the two together as a validation."""
    return ratings().eer_at_35c
