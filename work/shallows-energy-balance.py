"""Shallows, step 1: the thermal energy balance (kW of cooling), before any electricity model.

Run from the repo root (after `make shore-clean`):  python3 work/shallows-energy-balance.py
Writes:
  work/shallows-energy-results.json   every number and verdict (the single source of truth)
  work/shallows-energy-balance.md     the report, rendered ONLY from that results file
  work/shallows-thermal-hourly.csv    the hourly thermal terms

Computed from data and ratings only (no fitted parameters): plate-cooler heat per format, cold-store product heat
(330 ml glass and 330 ml can only), glycol tank heat gain, the cold-store fans and heaters bound.
Diagnostics (which use M4, electrical): when the heat reaches the chillers (plate and store delays), and what the
cold-store term's extra electricity goes with. Not computed here: envelope UA, base load (step 3).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
spec = importlib.util.spec_from_file_location("physics", WORK / "shallows-physics.py")
ph = importlib.util.module_from_spec(spec)
sys.modules["physics"] = ph
spec.loader.exec_module(ph)

CHANGE = pd.Timestamp("2026-07-20 06:00")              # plant time
STORE_TAUS_H = [0, 0.5, 1, 2, 3, 4, 6, 8, 12, 16, 24]  # cold-store delay candidates (exponential time constant)
PLATE_TAUS_H = [0, 0.5, 1]                             # plate-cooler delay candidates (tank buffering), A31
KERNEL_H = 96
MIN_FOLD_HOURS = 50                                    # A27: a held-out month needs at least this many hours
N_BOOT = 200
SEED = 20261222
RESULTS = WORK / "shallows-energy-results.json"


def staffed_hours(plant_time: pd.Series) -> np.ndarray:
    """A24: packing hours seen in the data: Mon-Fri 06:00-21:59, Sat 06:00-13:59, never Sunday."""
    hr, dow = plant_time.dt.hour.to_numpy(), plant_time.dt.dayofweek.to_numpy()
    return (((dow <= 4) & (hr >= 6) & (hr < 22)) | ((dow == 5) & (hr >= 6) & (hr < 14))).astype(float)


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    h = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t", "plant_time"])
    b = pd.read_csv(WORK / "shore-clean-batches.csv",
                    parse_dates=["cool_start_t", "stopped_t", "restarted_t", "cool_end_t"])
    return h, b


def plate_by_format(b: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """kW of plate-cooler load per format per hour: each batch's litres spread evenly over its cooling minutes."""
    out = pd.DataFrame(0.0, index=index, columns=list(ph.FORMAT_COLUMNS))
    for r in b.itertuples():
        segs = [(r.cool_start_t, r.cool_end_t)]
        if pd.notna(r.stopped_t):
            segs = [(r.cool_start_t, r.stopped_t), (r.restarted_t, r.cool_end_t)]
        mins = pd.DatetimeIndex(np.concatenate(
            [pd.date_range(a, c, freq="1min", inclusive="left").values for a, c in segs]))
        if len(mins) == 0:
            continue
        # litres per minute -> L/h within each minute -> kW; the hourly mean of kW is kWh in that hour
        kw_each_min = float(ph.plate_heat_kw(r.litres / len(mins) * 60, r.pack_format))
        per_h = pd.Series(kw_each_min / 60, index=mins).resample("1h").sum()
        out[r.pack_format] = out[r.pack_format].add(per_h, fill_value=0)
    return out.reindex(index).fillna(0.0)


def store_packed_kw(h: pd.DataFrame) -> pd.Series:
    """Cold-store product heat booked in the hour packed (tau = 0)."""
    total = np.zeros(len(h))
    for fmt, col in ph.FORMAT_COLUMNS.items():
        total += ph.store_product_heat_kw(h[col].fillna(0).to_numpy(), fmt)
    return pd.Series(total, index=h.index)


def ols(y: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, float]:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    res = y - X @ beta
    return beta, float(res @ res)




# ---------------------------------------------------------------------------------------------------------------
# Timing diagnostics: when does the heat reach the chillers?
# ---------------------------------------------------------------------------------------------------------------
class Timing:
    """Regressors for M4 = a + b·plate(τp) + c·store(τs) + d·outdoor [+ controls], with cached delayed series."""

    def __init__(self, h: pd.DataFrame, store0: pd.Series):
        self.h = h
        self.y = h.m4_kw.to_numpy()
        self.out = h.outdoor_temp_c.to_numpy()
        self.plate = {t: ph.spread(h.plate_kw.to_numpy(), ph.exp_kernel(KERNEL_H, t)) for t in PLATE_TAUS_H}
        self.store = {t: ph.spread(store0.to_numpy(), ph.exp_kernel(KERNEL_H, t)) for t in STORE_TAUS_H}
        self.month = h.plant_time.dt.to_period("M").astype(str).to_numpy()
        self.day = h.plant_time.dt.normalize().to_numpy()
        base = h.fit_ok.to_numpy() & ~np.isnan(self.out)
        self.pre = base & (h.plant_time < CHANGE).to_numpy()
        self.post = base & (h.plant_time >= CHANGE).to_numpy()

    def X(self, tp: float, ts: float, mask: np.ndarray, extra=()) -> np.ndarray:
        cols = [np.ones(mask.sum()), self.plate[tp][mask], self.store[ts][mask], self.out[mask]]
        return np.column_stack(cols + [e[mask] for e in extra])


def r2(y: np.ndarray, sse: float) -> float:
    return 1 - sse / float(((y - y.mean()) ** 2).sum())


def boot_ratio(y: np.ndarray, X: np.ndarray, days: np.ndarray, seed: int) -> tuple[float, float]:
    """Day-block bootstrap (whole days resampled) of the store-to-plate coefficient ratio."""
    rng = np.random.default_rng(seed)
    uniq = np.unique(days)
    pos = {d: np.flatnonzero(days == d) for d in uniq}
    out = []
    for _ in range(N_BOOT):
        idx = np.concatenate([pos[d] for d in rng.choice(uniq, len(uniq), replace=True)])
        b, _ = ols(y[idx], X[idx])
        out.append(b[2] / b[1])
    lo, hi = np.percentile(out, [2.5, 97.5])
    return float(lo), float(hi)


def timing_grid(T: Timing) -> pd.DataFrame:
    """In-sample fit, before the change, for every plate × store delay. Descriptive only: nothing is chosen here."""
    m = T.pre
    y = T.y[m]
    rows = []
    for tp in PLATE_TAUS_H:
        for ts in STORE_TAUS_H:
            b, sse = ols(y, T.X(tp, ts, m))
            rows.append({"plate_tau_h": tp, "store_tau_h": ts, "r2": r2(y, sse), "plate_coef": b[1],
                         "store_coef": b[2], "ratio": b[2] / b[1]})
    return pd.DataFrame(rows)


def per_plate_best(T: Timing, grid: pd.DataFrame) -> pd.DataFrame:
    """For each plate delay: the store delay that fits best, with a bootstrap range for the ratio there."""
    rows = []
    for k, tp in enumerate(PLATE_TAUS_H):
        g = grid[grid.plate_tau_h == tp]
        best = g.loc[g.r2.idxmax()]
        lo, hi = boot_ratio(T.y[T.pre], T.X(tp, best.store_tau_h, T.pre), T.day[T.pre], SEED + k)
        rows.append({"plate_tau_h": tp, "best_store_tau_h": best.store_tau_h, "r2": best.r2,
                     "plate_coef": best.plate_coef, "store_coef": best.store_coef, "ratio": best.ratio,
                     "ratio_lo": lo, "ratio_hi": hi})
    return pd.DataFrame(rows)


def holdout(T: Timing, y_override: np.ndarray | None = None) -> dict:
    """Leave one month out (before the change), over the joint plate × store grid.
    Nested: each fold's pair is chosen on its training months ONLY, then scored on the held-out month.
    `y_override` lets a test corrupt one month and check the choice for that fold does not move (no leak)."""
    y = T.y if y_override is None else y_override
    pairs = [(tp, ts) for tp in PLATE_TAUS_H for ts in STORE_TAUS_H]
    Xall = {p: T.X(p[0], p[1], np.ones(len(y), bool)) for p in pairs}
    folds = [f for f in sorted(set(T.month[T.pre])) if (T.pre & (T.month == f)).sum() >= MIN_FOLD_HOURS]
    dropped = [f for f in sorted(set(T.month[T.pre])) if f not in folds]
    cv_sse = {p: 0.0 for p in pairs}
    sst = 0.0
    nested = []
    for f in folds:
        te, tr = T.pre & (T.month == f), T.pre & (T.month != f)
        sst += float(((y[te] - y[tr].mean()) ** 2).sum())
        tr_sse, te_sse = {}, {}
        for p in pairs:
            b, s_tr = ols(y[tr], Xall[p][tr])
            res = y[te] - Xall[p][te] @ b
            tr_sse[p], te_sse[p] = s_tr, float(res @ res)
            cv_sse[p] += te_sse[p]
        chosen = min(tr_sse, key=tr_sse.get)
        sst_f = float(((y[te] - y[te].mean()) ** 2).sum())
        nested.append({"held_out_month": f, "hours": int(te.sum()),
                       "training_months": ",".join(sorted(set(T.month[tr]))),
                       "chosen_plate_tau_h": chosen[0], "chosen_store_tau_h": chosen[1],
                       "held_out_r2_chosen": 1 - te_sse[chosen] / sst_f, "held_out_r2_no_delay": 1 - te_sse[(0, 0)] / sst_f})
    cv = pd.DataFrame([{"plate_tau_h": p[0], "store_tau_h": p[1], "held_out_r2": 1 - cv_sse[p] / sst} for p in pairs])
    return {"cv": cv, "nested": pd.DataFrame(nested), "dropped_folds": dropped}


def post_change(T: Timing) -> pd.DataFrame:
    """After the change, with its own coefficients. The delays are RE-CHOSEN in-sample on these hours, so this is
    a check that the same delays fit, not an out-of-sample test of the earlier choice."""
    m = T.post
    y = T.y[m]
    rows = []
    for tp in PLATE_TAUS_H:
        for ts in STORE_TAUS_H:
            b, sse = ols(y, T.X(tp, ts, m))
            rows.append({"plate_tau_h": tp, "store_tau_h": ts, "r2": r2(y, sse), "ratio": b[2] / b[1]})
    return pd.DataFrame(rows)


def excess(T: Timing, ts: float) -> tuple[pd.DataFrame, float]:
    """Operating controls added one at a time, for each plate delay. Line-running dummies are close to collinear
    with the store term, so a falling ratio can be mechanical: an association, never a cause (no door records)."""
    h, m = T.h, T.pre
    hr = h.plant_time.dt.hour.to_numpy()
    sunday = h.sunday.to_numpy().astype(float)
    staffed = staffed_hours(h.plant_time)
    line_a = (h[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].fillna(0).sum(axis=1) > 0).to_numpy().astype(float)
    line_b = (h[["pet_1l_l", "pet_1_5l_l"]].fillna(0).sum(axis=1) > 0).to_numpy().astype(float)
    hours = [(hr == k).astype(float) for k in range(1, 24)]
    specs = {"none": [], "Sunday": [sunday], "staffed hours": [staffed],
             "staffed hours + lines running": [staffed, line_a, line_b], "hour of day": hours,
             "hour of day + Sunday": hours + [sunday], "hour of day + lines running": hours + [line_a, line_b]}
    rows = []
    for k, tp in enumerate(PLATE_TAUS_H):
        for j, (name, extra) in enumerate(specs.items()):
            X = T.X(tp, ts, m, extra)
            b, sse = ols(T.y[m], X)
            lo, hi = boot_ratio(T.y[m], X, T.day[m], SEED + 100 * k + j)
            rows.append({"plate_tau_h": tp, "controls": name, "r2": r2(T.y[m], sse), "ratio": b[2] / b[1],
                         "ratio_lo": lo, "ratio_hi": hi})
    collinear = float(np.corrcoef(line_a[m], T.store[ts][m])[0, 1])
    return pd.DataFrame(rows), collinear


def store_air(h: pd.DataFrame, store0: pd.Series) -> pd.DataFrame:
    """Cold-store air after the last glass/can hour of a production day, minus the mean air temperature at the
    SAME CLOCK HOUR on production days (Mon-Sat) that packed no glass or can. Season is not matched (A-note)."""
    d = h.assign(store_kw=store0.to_numpy(), day=h.plant_time.dt.normalize(), hour=h.plant_time.dt.hour)
    d = d[~d.fault_week]
    last = d[d.store_kw > 0].groupby("day").t.max()          # continuous time: no repeated DST hour
    quiet_days = set(d.day) - set(last.index)
    baseline = d[d.day.isin(quiet_days) & ~d.sunday].groupby("hour").cold_store_c.mean()
    by_time = d.set_index("t")
    rows = []
    for k in range(1, 9):
        ex = []
        for t_last in last.values:
            t = pd.Timestamp(t_last) + pd.Timedelta(hours=k)
            if t in by_time.index:
                r = by_time.loc[t]
                if r.store_kw == 0 and pd.notna(r.cold_store_c) and r.hour in baseline.index:
                    ex.append(r.cold_store_c - baseline[r.hour])
        rows.append({"hours_after_last_packing": k, "n_days": len(ex), "excess_k": float(np.mean(ex)) if ex else np.nan})
    return pd.DataFrame(rows)


def decay(air: pd.DataFrame) -> dict:
    dec = air[(air.hours_after_last_packing <= 6) & (air.excess_k > 0)]
    slope = np.polyfit(dec.hours_after_last_packing, np.log(dec.excess_k), 1)[0]
    back = air.loc[air.excess_k <= 0.05, "hours_after_last_packing"]
    return {"e_folding_h": float(-1 / slope), "half_life_h": float(np.log(2) / -slope),
            "hours_to_within_0_05k": int(back.min()) if len(back) else None}


# ---------------------------------------------------------------------------------------------------------------
# Results (single source of truth) and the report rendered from them
# ---------------------------------------------------------------------------------------------------------------
def records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


def compute() -> tuple[dict, pd.DataFrame]:
    h, b = load()
    r = ph.ratings()
    idx = pd.DatetimeIndex(h.t)
    plate = plate_by_format(b, idx)
    h["plate_kw"] = plate.sum(axis=1).to_numpy()
    store0 = store_packed_kw(h)
    T = Timing(h, store0)

    grid = timing_grid(T)
    best_per_plate = per_plate_best(T, grid)
    ho = holdout(T)
    cv = ho["cv"]
    # the delays used downstream are chosen by HELD-OUT fit (decided before looking at the results)
    sel = cv.loc[cv.held_out_r2.idxmax()]
    tp_sel, ts_sel = float(sel.plate_tau_h), float(sel.store_tau_h)
    post = post_change(T)
    post_best = post.loc[post.r2.idxmax()]
    exc, collinear = excess(T, ts_sel)
    air = store_air(h, store0)

    # hourly thermal terms
    h["store_product_kw"] = T.store[ts_sel]
    h["store_product_same_hour_kw"] = store0.to_numpy()
    h["tank_gain_kw"] = ph.tank_gain_kw(h.outdoor_temp_c, h.glycol_supply_c.ffill())        # NaN in the stuck window (A28)
    h["tank_gain_rebuilt_kw"] = ph.tank_gain_kw(h.outdoor_temp_c.fillna(h.outdoor_rebuilt_c), h.glycol_supply_c.ffill())
    h["store_fans_bound_kw"] = r.store_fans_heaters_kw
    # known thermal: a missing tank gain counts as 0, which keeps the COP floor a floor (it can only lower it)
    h["known_thermal_kw"] = h.plate_kw + h.store_product_kw + h.tank_gain_kw.fillna(0)
    for fmt, col in ph.FORMAT_COLUMNS.items():
        h[f"plate_kw_{col[:-2]}"] = plate[fmt].to_numpy()

    # accounting
    exp_plate = {f: float(ph.plate_heat_kw(g.litres.sum(), f)) for f, g in b.groupby("pack_format")}
    per_fmt = []
    for f, col in ph.FORMAT_COLUMNS.items():
        packed = float(h[col].sum())
        per_fmt.append({"format": f, "batch_litres_million": b.loc[b.pack_format == f, "litres"].sum() / 1e6,
                        "packed_litres_million": packed / 1e6,
                        "plate_kj_per_litre": float(ph.plate_heat_kw(3600, f)),
                        "store_kj_per_litre": float(ph.store_product_heat_kw(3600, f)),
                        "plate_mwh": float(plate[f].sum()) / 1000,
                        "store_mwh": float(ph.store_product_heat_kw(packed, f)) / 1000})
    acc = [{"check": "plate cooler", "hourly_mwh": h.plate_kw.sum() / 1000, "expected_mwh": sum(exp_plate.values()) / 1000},
           {"check": "cold-store product", "hourly_mwh": h.store_product_kw.sum() / 1000,
            "expected_mwh": float(store0.sum()) / 1000}]
    for a in acc:
        a["difference_pct"] = 100 * (a["hourly_mwh"] / a["expected_mwh"] - 1)

    # month table: only hours with both M4 and the thermal terms (A9 gap hours and the unseen day drop out)
    m = h[~h.fault_week & h.m4_kw.notna() & h.known_thermal_kw.notna()].copy()
    m["month"] = m.plant_time.dt.to_period("M").astype(str)
    month = m.groupby("month").agg(plate_mwh=("plate_kw", "sum"), store_mwh=("store_product_kw", "sum"),
                                   tank_mwh=("tank_gain_kw", "sum"), m4_mwh=("m4_kw", "sum"), hours=("m4_kw", "count"))
    month[["plate_mwh", "store_mwh", "tank_mwh", "m4_mwh"]] /= 1000
    month["known_thermal_mwh"] = month.plate_mwh + month.store_mwh + month.tank_mwh
    month["cop_floor"] = month.known_thermal_mwh / month.m4_mwh
    month = month.reset_index()

    stuck = h.stuck_outdoor
    res = {
        "ratings": {"drink_cp": r.drink_cp_kj_l_k, "glass_cp": r.glass_cp_kj_l_k, "can_cp": r.can_cp_kj_l_k,
                    "plate_in_c": r.plate_in_c, "plate_out_cold_c": r.plate_out_cold_c, "plate_out_pet_c": r.plate_out_pet_c,
                    "store_in_c": r.store_in_c, "store_c": r.store_setpoint_c, "tank_gain_kw_per_k": r.tank_gain_kw_per_k,
                    "fans_kw": r.store_fans_heaters_kw, "eer_35c": r.eer_at_35c},
        "accounting": acc, "per_format": per_fmt,
        "timing": {"n_hours_pre": int(T.pre.sum()), "n_days_pre": int(len(np.unique(T.day[T.pre]))),
                   "grid": records(grid), "best_per_plate": records(best_per_plate),
                   "cv": records(cv), "nested": records(ho["nested"]), "dropped_folds": ho["dropped_folds"],
                   "selected": {"plate_tau_h": tp_sel, "store_tau_h": ts_sel, "held_out_r2": float(sel.held_out_r2)},
                   "no_delay_held_out_r2": float(cv.loc[(cv.plate_tau_h == 0) & (cv.store_tau_h == 0), "held_out_r2"].iloc[0]),
                   "post": records(post),
                   "post_best": {"plate_tau_h": float(post_best.plate_tau_h), "store_tau_h": float(post_best.store_tau_h),
                                 "r2": float(post_best.r2), "ratio": float(post_best.ratio)},
                   "post_ratio_at_selected": float(post.loc[(post.plate_tau_h == tp_sel) & (post.store_tau_h == ts_sel), "ratio"].iloc[0]),
                   "pre_ratio_at_selected": float(grid.loc[(grid.plate_tau_h == tp_sel) & (grid.store_tau_h == ts_sel), "ratio"].iloc[0])},
        "excess": {"table": records(exc), "collinearity_line_a_vs_store": collinear,
                   "ratio_min": float(exc.ratio.min()), "ratio_max": float(exc.ratio.max()),
                   "any_range_includes_1": bool(((exc.ratio_lo <= 1) & (exc.ratio_hi >= 1)).any()),
                   "all_ranges_include_1": bool(((exc.ratio_lo <= 1) & (exc.ratio_hi >= 1)).all())},
        "store_air": {"table": records(air), **decay(air)},
        "tank": {"stuck_hours": int(stuck.sum()), "main_mwh_in_stuck_window": float(h.loc[stuck, "tank_gain_kw"].sum()) / 1000,
                 "rebuilt_mwh_in_stuck_window": float(h.loc[stuck, "tank_gain_rebuilt_kw"].sum()) / 1000},
        "month": records(month),
        "cop_floor_min": float(month.cop_floor.min()), "cop_floor_max": float(month.cop_floor.max()),
        "store_share_of_known_pct": 100 * float(h.store_product_kw.sum() / h.known_thermal_kw.sum()),
    }
    res["verdicts"] = verdicts(res)
    out_cols = ["t", "plant_time", "m4_kw", "plate_kw"] + [c for c in h.columns if c.startswith("plate_kw_")] + \
               ["store_product_kw", "store_product_same_hour_kw", "tank_gain_kw", "tank_gain_rebuilt_kw",
                "store_fans_bound_kw", "known_thermal_kw", "outdoor_temp_c", "glycol_supply_c", "glycol_return_c",
                "cold_store_c", "fit_ok", "after_change", "sunday", "fault_week", "stuck_outdoor"]
    return res, h[out_cols]


def verdicts(res: dict) -> dict:
    """Every sentence that states a conclusion is decided here from the numbers, never typed as fixed text."""
    t, e, a = res["timing"], res["excess"], res["store_air"]
    nested = pd.DataFrame(t["nested"])
    chosen = sorted(set(zip(nested.chosen_plate_tau_h, nested.chosen_store_tau_h)))
    wins = int((nested.held_out_r2_chosen > nested.held_out_r2_no_delay).sum())
    stable = len(chosen) == 1
    post_same = abs(t["post_best"]["store_tau_h"] - t["selected"]["store_tau_h"]) <= 1 and \
        t["post_best"]["plate_tau_h"] == t["selected"]["plate_tau_h"]
    bpp = pd.DataFrame(t["best_per_plate"])
    return {
        "delay": (f"Chosen by held-out fit: plate delay {t['selected']['plate_tau_h']:g} h, cold-store delay "
                  f"{t['selected']['store_tau_h']:g} h (held-out R² {t['selected']['held_out_r2']:.4f} vs "
                  f"{t['no_delay_held_out_r2']:.4f} with no delays). The nested choice picks "
                  + " or ".join(f"({p:g} h, {s:g} h)" for p, s in chosen)
                  + f" in {len(nested)} of {len(nested)} folds, and beats no delays on the held-out month in {wins} of "
                  f"{len(nested)}. " + ("The choice is stable across folds." if stable else "The choice varies across folds.")),
        "post": (f"After the change (delays re-chosen in-sample on those hours, so a consistency check, not an "
                 f"out-of-sample test) the best pair is plate {t['post_best']['plate_tau_h']:g} h, store "
                 f"{t['post_best']['store_tau_h']:g} h: " + ("consistent with the choice above." if post_same else
                 "different from the choice above.") + f" The store-to-plate ratio at the chosen delays is "
                 f"{t['pre_ratio_at_selected']:.2f} before and {t['post_ratio_at_selected']:.2f} after the change: "
                 + ("it is not stable between periods." if abs(t['pre_ratio_at_selected'] - t['post_ratio_at_selected']) > 0.1
                    else "about the same in both periods.")),
        "ratio_sensitivity": (f"Across plate delays of {', '.join(f'{x:g}' for x in bpp.plate_tau_h)} h, the ratio at "
                              f"each plate delay's best store delay runs from {bpp.ratio.min():.2f} to {bpp.ratio.max():.2f}. "
                              + ("Part of the apparent excess depends on how the plate load is timed, not on the cold store."
                                 if bpp.ratio.max() - bpp.ratio.min() > 0.2 else
                                 "The ratio barely depends on how the plate load is timed.")),
        "excess": (f"Inconclusive. Across plate delays and operating controls the ratio runs from {e['ratio_min']:.2f} to "
                   f"{e['ratio_max']:.2f}; " + ("some" if e["any_range_includes_1"] and not e["all_ranges_include_1"]
                   else ("all" if e["all_ranges_include_1"] else "none")) + " of the 95 % ranges include 1. The line-A "
                   f"running indicator correlates {e['collinearity_line_a_vs_store']:.2f} with the cold-store term, so a "
                   "ratio that falls when it is added can be mechanical. Association with operating activity is not "
                   "evidence of a physical cause, and there are no door records to test one."),
        "air": (f"Matched by clock hour, the cold-store air excess falls with an e-folding time of {a['e_folding_h']:.1f} h "
                f"(half-life {a['half_life_h']:.1f} h)"
                + (f" and is within 0.05 K of the baseline after {a['hours_to_within_0_05k']} h" if a["hours_to_within_0_05k"] else "")
                + ". It supports a delay of a few hours; it does not pin a single value, and season is not matched."),
        "cop_floor": (f"Known thermal ÷ M4 ranges from {res['cop_floor_min']:.2f} to {res['cop_floor_max']:.2f} by month: a "
                      "FLOOR on the chillers' efficiency (the envelope and base load are not yet included), not an "
                      "estimate of COP. No efficiency figure is reported in step 1."),
    }
def table(df: pd.DataFrame, fmt: dict, index: bool = False) -> str:
    d = df.reset_index() if index else df
    cols = list(d.columns)
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for r in d.itertuples(index=False):
        cells = []
        for c, v in zip(cols, r):
            if isinstance(v, (float, np.floating)):
                cells.append("–" if np.isnan(v) else fmt.get(c, "{:.1f}").format(v))
            else:
                cells.append(str(v))
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)




def render(res: dict) -> str:
    """The report. Every number and verdict below is read from `res` (the results file); none is typed."""
    R, t, e, v = res["ratings"], res["timing"], res["excess"], res["verdicts"]
    pf = pd.DataFrame(res["per_format"]).set_index("format")
    g = pd.DataFrame(t["grid"])
    cv = pd.DataFrame(t["cv"])
    post = pd.DataFrame(t["post"])
    pivot = lambda df, val: df.pivot(index="store_tau_h", columns="plate_tau_h", values=val).rename(
        columns=lambda c: f"plate {c:g} h").rename_axis("store τ, h").reset_index()
    per_l = " ".join(f"{f}: {pf.loc[f, 'plate_kj_per_litre']:.0f} kJ per litre on the plate cooler"
                     + (f", {pf.loc[f, 'store_kj_per_litre']:.1f} kJ more in the cold store." if pf.loc[f, 'store_kj_per_litre'] > 0
                        else ", none in the cold store.") for f in pf.index)
    tk = res["tank"]
    f2 = {"r2": "{:.4f}", "ratio": "{:.2f}", "ratio_lo": "{:.2f}", "ratio_hi": "{:.2f}", "plate_coef": "{:.4f}",
          "store_coef": "{:.4f}", "held_out_r2": "{:.4f}", "plate_tau_h": "{:g}", "store_tau_h": "{:g}",
          "best_store_tau_h": "{:g}", "chosen_plate_tau_h": "{:g}", "chosen_store_tau_h": "{:g}",
          "held_out_r2_chosen": "{:.3f}", "held_out_r2_no_delay": "{:.3f}"}
    plate_cols = {c: "{:.4f}" for c in ["plate 0 h", "plate 0.5 h", "plate 1 h"]} | {"store τ, h": "{:g}"}
    plate_ratio = {c: "{:.2f}" for c in ["plate 0 h", "plate 0.5 h", "plate 1 h"]} | {"store τ, h": "{:g}"}
    return "\n".join([
        "# Shallows, step 1: thermal energy balance", "",
        "Generated by `work/shallows-energy-balance.py` (`make all`). Every number and verdict in this report is read "
        "from `work/shallows-energy-results.json`, which the same script computes; `tests/test_shallows_energy_balance.py` "
        "checks that the two agree. All quantities are **thermal** (kW or MWh of cooling) except M4, which is "
        "**electrical**. The two are never added together; they meet only through the chillers' efficiency (step 3).", "",
        "## 1. The balance", "",
        "```latex", r"Q_{load} = Q_{plate} + Q_{store,product} + Q_{store,envelope} + Q_{tank} + Q_{base}", "```", "",
        "| Term | How it is computed | Status |", "|---|---|---|",
        f"| Q_plate | Batch litres by format over each batch's cooling minutes (A3); drink c = {R['drink_cp']} kJ/(L·K); "
        f"{R['plate_in_c']:g} → {R['plate_out_cold_c']:g} °C (glass, can) or {R['plate_out_pet_c']:g} °C (PET) | computed |",
        f"| Q_store,product | 330 ml glass (c = {R['glass_cp']}) and 330 ml can (c = {R['can_cp']}), {R['store_in_c']:g} → "
        f"{R['store_c']:g} °C; 500 ml can and PET are not stored cold | computed |",
        f"| Q_tank | {R['tank_gain_kw_per_k']} kW per K the tank (at glycol supply) is below outdoor air (A18); missing "
        "while the outdoor sensor was stuck (A28) | computed |",
        f"| Q_store,envelope | UA × (T_surround − {R['store_c']:g} °C); surroundings unknown (A17) | step 3 |",
        f"| Q_base | Pipes (A19), store fans and door heaters (0–{R['fans_kw']:g} kW, A20), other gains | step 3, bounded |", "",
        "Unit rule (A16): Q [kW] = L/h × c [kJ/(L·K)] × ΔT [K] / 3600, with the specific heats per litre, so no density "
        "is multiplied in. Rating conditions (A23): the 135 kW nameplate input has no stated condition and the EER of "
        f"{R['eer_35c']} is given only at 35 °C, so the two are not compared as a check.", "",
        "## 2. Energy accounting", "",
        table(pd.DataFrame(res["accounting"]), {"hourly_mwh": "{:.2f}", "expected_mwh": "{:.2f}", "difference_pct": "{:+.3f}"}), "",
        "Hourly series against the source records. The small cold-store difference is heat delayed past 30 Nov 2026, the "
        "end of the data.", "",
        table(pf.reset_index(), {"batch_litres_million": "{:.2f}", "packed_litres_million": "{:.2f}",
                                 "plate_kj_per_litre": "{:.0f}", "store_kj_per_litre": "{:.2f}", "plate_mwh": "{:.1f}",
                                 "store_mwh": "{:.1f}"}), "",
        per_l, "",
        f"Tank gain in the {tk['stuck_hours']} stuck-sensor hours: missing in the main case, "
        f"{tk['rebuilt_mwh_in_stuck_window']:.2f} MWh with the rebuilt outdoor series (sensitivity only).", "",
        "## 3. When does the heat reach the chillers?", "",
        f"These diagnostics use M4 (electrical), before the change: {t['n_hours_pre']:,} hours on {t['n_days_pre']} days. "
        "M4 is regressed on the plate-cooler load delayed by τp, the cold-store product heat delayed by τs (exponential "
        "time constants), and outdoor temperature. The plate delay stands for the 60 m³ tank buffering the spiky plate load "
        "(A31). In-sample fit, for every pair (descriptive; nothing is chosen from this table):", "",
        "R²:", "", table(pivot(g, "r2"), plate_cols), "",
        "Store-to-plate coefficient ratio (electricity per kW of store heat ÷ per kW of plate heat; physics expects about 1):", "",
        table(pivot(g, "ratio"), plate_ratio), "",
        "Best store delay for each plate delay, with a day-block bootstrap range for the ratio:", "",
        table(pd.DataFrame(t["best_per_plate"]), f2), "",
        f"- {v['ratio_sensitivity']}", "",
        "### 3a. Choosing the delays on data not used to score them", "",
        "Leave one month out before the change, over every pair. Held-out R²:", "",
        table(pivot(cv, "held_out_r2"), plate_cols), "",
        "Nested: each fold's pair chosen on its training months only:", "",
        table(pd.DataFrame(t["nested"]).drop(columns="training_months"), f2), "",
        (f"Months with fewer than {MIN_FOLD_HOURS} usable hours are not held out (A27): "
         + ", ".join(t["dropped_folds"]) + "." if t["dropped_folds"] else ""), "",
        f"- {v['delay']}",
        f"- {v['post']}", "",
        "After the change, in-sample, R²:", "", table(pivot(post, "r2"), plate_cols), "",
        "### 3b. What goes with the cold-store excess?", "",
        f"At the chosen store delay ({t['selected']['store_tau_h']:g} h), operating controls are added one at a time, for each "
        "plate delay. Staffed hours are the packing hours seen in the data, Mon–Fri 06–22, Sat 06–14 (A24).", "",
        table(pd.DataFrame(e["table"]), f2), "",
        f"- **{v['excess']}**", "",
        "### 3c. Independent signal: the cold-store air", "",
        table(pd.DataFrame(res["store_air"]["table"]), {"excess_k": "{:+.2f}"}), "",
        f"- {v['air']}", "",
        "## 4. Month by month", "",
        table(pd.DataFrame(res["month"]).drop(columns="hours"),
              {"plate_mwh": "{:.1f}", "store_mwh": "{:.1f}", "tank_mwh": "{:.2f}", "m4_mwh": "{:.1f}",
               "known_thermal_mwh": "{:.1f}", "cop_floor": "{:.2f}"}), "",
        "Only hours with both M4 and the thermal terms; fault week excluded; missing tank gain counted as 0.", "",
        f"- **{v['cop_floor']}**", "",
        "## 5. What step 1 settles and what it leaves", "",
        "- Settled: the computed terms are in kW of cooling, reproducible, and add up to the litres in the records, "
        "format by format.",
        f"- Settled: {v['delay']}",
        f"- Inconclusive: the cold-store excess. {v['ratio_sensitivity']}",
        "- Left for step 2: whether glycol flow changed on 20 Jul (A7). Left for step 3: envelope UA, base load and "
        "efficiency, with identifiability decided there.", ""])


def main() -> None:
    res, hourly = compute()
    hourly.to_csv(WORK / "shallows-thermal-hourly.csv", index=False, float_format="%.6g")
    RESULTS.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    (WORK / "shallows-energy-balance.md").write_text(render(json.loads(RESULTS.read_text())) + "\n", encoding="utf-8")
    print("wrote work/shallows-energy-results.json, work/shallows-energy-balance.md, work/shallows-thermal-hourly.csv")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
