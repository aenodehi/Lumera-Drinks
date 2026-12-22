"""Shallows, step 2: the A7 investigation. Did the effective glycol flow change on 20 Jul 2026?

Run from the repo root (after `make shallows-energy`):  python3 work/shallows-a7.py
Writes work/shallows-a7-results.json (every number and verdict) and work/shallows-a7.md (rendered only from it).

Physics: Q = ṁ · c · ΔT. The glycol sensors sit at the chiller outlet (supply) and inlet (return) (data/README.txt),
so for the heat the chillers remove, Q / ΔT is proportional to the total glycol flow through the chillers. There is
no flow meter: Q / ΔT is used ONLY as a relative proxy, normalised to the post-repair period, never as a measured or
absolute flow. Q is the thermal estimate from step 1 (plate cooler, cold-store product, tank gain), never M4 itself.
One indirect link is disclosed and tested: step 1 chose the cold-store delay using M4.

The bypass repair and the setpoint change happened together, so no before/after difference is attributed to the
repair alone. The envelope and base loads are omitted from Q: allowances are tested, and one model fits the omitted
load as an offset.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
spec = importlib.util.spec_from_file_location("physics", WORK / "shallows-physics.py")
ph = importlib.util.module_from_spec(spec)
sys.modules["physics"] = ph
spec.loader.exec_module(ph)

CHANGE = pd.Timestamp("2026-07-20 06:00")
CHANGE_DAY = CHANGE.normalize()
UNSEEN_DAY = pd.Timestamp("2026-08-27")
WINDOWS_W = {"±10 weeks": 10, "±6 weeks": 6}
MAIN_WINDOW = "±10 weeks"
BASE_KW = [0, 40, 80, 120]       # omitted base load allowance, kW (A34, widened after review)
UA_KW_K = [0, 1.0, 2.0]          # omitted envelope allowance, kW/K × (outdoor − store setpoint) (A34)
METHODS = ["regression, free slope", "regression, slope 1", "matched cells", "linear, fitted offset"]
N_BOOT = 2000                    # main bootstrap
SEEDS = [20261222 + k for k in range(5)]
N_BOOT_SEED = 1000               # per seed, for the seed-sensitivity check
EQUIV_PCT, AGREE_SHARE = 5.0, 0.8
MIN_IDLE_HOURS = 20
RESULTS = WORK / "shallows-a7-results.json"


# ---------------------------------------------------------------------------------------------------------------
# Verdict rule (A35). Per method: Consistent if its 95 % range excludes 0 and >= 80 % of its robustness cases share
# its sign; Not consistent if its range lies within ±5 % and >= 80 % of its cases do too; else Inconclusive.
# Overall (amended after the step-2 review, option b): Consistent or Not consistent only if EVERY method gives that
# label; otherwise Inconclusive.
# ---------------------------------------------------------------------------------------------------------------
def method_label(effect: float, ci: tuple[float, float], cases) -> str:
    cases = np.asarray(cases, float)
    if (ci[0] > 0 or ci[1] < 0) and float((np.sign(cases) == np.sign(effect)).mean()) >= AGREE_SHARE:
        return "Consistent"
    if -EQUIV_PCT <= ci[0] and ci[1] <= EQUIV_PCT and float((np.abs(cases) <= EQUIV_PCT).mean()) >= AGREE_SHARE:
        return "Not consistent"
    return "Inconclusive"


def overall_label(labels: list[str]) -> str:
    return labels[0] if len(set(labels)) == 1 and labels[0] != "Inconclusive" else "Inconclusive"


# ---------------------------------------------------------------------------------------------------------------
def staffed(plant_time: pd.Series) -> np.ndarray:
    """A24: Mon-Fri 06:00-21:59, Sat 06:00-13:59."""
    hr, dow = plant_time.dt.hour.to_numpy(), plant_time.dt.dayofweek.to_numpy()
    return (((dow <= 4) & (hr >= 6) & (hr < 22)) | ((dow == 5) & (hr >= 6) & (hr < 14))).astype(float)


def load() -> pd.DataFrame:
    th = pd.read_csv(WORK / "shallows-thermal-hourly.csv", parse_dates=["t", "plant_time"])
    cl = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t"])
    cols = ["t", "glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l", "outdoor_rebuilt_c"]
    h = th.merge(cl[cols], on="t", how="left")
    h["dt_k"] = h.glycol_return_c - h.glycol_supply_c
    h["staffed"] = staffed(h.plant_time)
    return h


def storage_kwh(supply_start_c: float, supply_end_c: float) -> float:
    """Heat stored in the glycol tank between two readings: positive when the tank warmed (the chillers then removed
    that much LESS than the load). The tank is taken to sit at the supply temperature (A18)."""
    return ph.tank_storage_kwh_per_k() * (supply_end_c - supply_start_c)


def daily(h: pd.DataFrame, use_rebuilt: bool = False, store_col: str = "store_product_kw") -> pd.DataFrame:
    """One row per day: heat removed from the loads (kWh, from thermal terms only), mean ΔT, mix, weather, day type,
    staffed hours. Storage runs midnight to midnight: last supply reading of the day minus that of the day before."""
    d = h[~h.fault_week & (h.plant_time.dt.normalize() != UNSEEN_DAY)].copy()
    out_c = d.outdoor_temp_c.fillna(d.outdoor_rebuilt_c) if use_rebuilt else d.outdoor_temp_c
    d["q_kw"] = d.plate_kw + d[store_col] + ph.tank_gain_kw(out_c, d.glycol_supply_c.ffill())
    d["out_c"] = out_c
    d["cold_l"] = d[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].fillna(0).sum(axis=1)
    d["all_l"] = d[["glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l"]].fillna(0).sum(axis=1)
    d["day"] = d.plant_time.dt.normalize()
    g = d.groupby("day")
    sp = ph.ratings().store_setpoint_c
    out = pd.DataFrame({
        "hours": g.dt_k.count(), "q_kwh": g.q_kw.sum(min_count=1), "dt_mean_k": g.dt_k.mean(),
        "out_mean_c": g.out_c.mean(), "out_hours": g.out_c.count(),
        "excess_out_kh": g.out_c.apply(lambda v: np.maximum(0, v - sp).sum()),
        "cold_l": g.cold_l.sum(), "all_l": g.all_l.sum(), "staffed_h": g.staffed.sum(),
        "supply_last_c": g.glycol_supply_c.last()})
    out["supply_prev_c"] = out.supply_last_c.shift(1)
    out = out[(out.hours >= 22) & (out.out_hours >= 22)]
    out["storage_kwh"] = [storage_kwh(a, b) if pd.notna(a) else 0.0 for a, b in zip(out.supply_prev_c, out.supply_last_c)]
    out["removed_kwh"] = out.q_kwh - out.storage_kwh
    out["cold_share"] = np.where(out.all_l > 0, out.cold_l / out.all_l.where(out.all_l > 0, 1), np.nan)
    out["dow"] = out.index.dayofweek
    out["after"] = (out.index > CHANGE_DAY).astype(float)
    return out[out.index != CHANGE_DAY]                      # 20 Jul itself is mixed: dropped (A36)


def with_allowance(dd: pd.DataFrame, base_kw: float, ua: float) -> pd.Series:
    return dd.removed_kwh + base_kw * dd.hours + ua * dd.excess_out_kh


def ols(y, X):
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return b


def controls(d: pd.DataFrame) -> list[np.ndarray]:
    share = np.nan_to_num(d.cold_share.to_numpy(), nan=0.0)
    return [d.out_mean_c.to_numpy(), share, (d.all_l > 0).to_numpy().astype(float),
            (d.dow == 5).to_numpy().astype(float), (d.dow == 6).to_numpy().astype(float), d.staffed_h.to_numpy()]


def effect(method: str, dd: pd.DataFrame, q: pd.Series) -> float:
    """Change in the relative flow proxy Q/ΔT after 20 Jul at matched conditions, in %."""
    ok = (q > 0) & (dd.dt_mean_k > 0)
    d, qq = dd[ok], q[ok]
    qbar = (qq / d.hours).to_numpy()
    after = d.after.to_numpy()
    if method == "matched cells":
        return strata_effect(d, qbar)
    if method == "linear, fitted offset":
        # ΔT = (Q + B) / F  ->  ΔT = α + α'·after + β·Q + β'·after·Q + controls;  F ∝ 1/slope
        X = np.column_stack([np.ones(len(d)), after, qbar, after * qbar] + controls(d))
        b = ols(d.dt_mean_k.to_numpy(), X)
        return float(100 * (b[2] / (b[2] + b[3]) - 1))
    y, lq = np.log(d.dt_mean_k.to_numpy()), np.log(qbar)
    cols = [np.ones(len(d))] + controls(d) + [after]
    b = ols(y - lq, np.column_stack(cols)) if method == "regression, slope 1" else ols(y, np.column_stack([lq] + cols))
    return float(100 * (np.exp(-b[-1]) - 1))


def strata_effect(d: pd.DataFrame, qbar: np.ndarray) -> float:
    d = d.assign(proxy=qbar / d.dt_mean_k.to_numpy(), qb=qbar,
                 daytype=np.select([d.dow == 6, d.dow == 5], ["Sun", "Sat"], "Mon-Fri"))
    for c, src in [("qbin", d.qb), ("obin", d.out_mean_c), ("sbin", d.cold_share.fillna(-1))]:
        d[c] = pd.qcut(src.rank(method="first"), 3, labels=False)
    num = den = 0.0
    for _, cell in d.groupby(["qbin", "obin", "sbin", "daytype"]):
        a, b = cell[cell.after == 1], cell[cell.after == 0]
        if len(a) and len(b):
            w = min(len(a), len(b))
            num += w * np.log(a.proxy.mean() / b.proxy.mean())
            den += w
    return float(100 * (np.exp(num / den) - 1)) if den else float("nan")


def fitted_offset_kw(dd: pd.DataFrame, q: pd.Series) -> float:
    """The omitted load implied by the linear model before the change, at mean controls: B = α / β (kW)."""
    ok = (q > 0) & (dd.dt_mean_k > 0)
    d = dd[ok]
    qbar = (q[ok] / d.hours).to_numpy()
    after = d.after.to_numpy()
    ctl = controls(d)
    b = ols(d.dt_mean_k.to_numpy(), np.column_stack([np.ones(len(d)), after, qbar, after * qbar] + ctl))
    alpha = b[0] + np.array([c.mean() for c in ctl]) @ b[4:]
    return float(alpha / b[2])


def window(dd: pd.DataFrame, weeks: int) -> pd.DataFrame:
    lo, hi = CHANGE_DAY - pd.Timedelta(weeks=weeks), CHANGE_DAY + pd.Timedelta(weeks=weeks)
    return dd[(dd.index >= lo) & (dd.index < hi)]


def common_support(dd: pd.DataFrame) -> pd.DataFrame:
    """Only days whose glass/can share lies in the range both periods cover (no extrapolation in mix)."""
    s = dd.cold_share
    lo = max(s[dd.after == 0].min(), s[dd.after == 1].min())
    hi = min(s[dd.after == 0].max(), s[dd.after == 1].max())
    return dd[(s >= lo) & (s <= hi)]


def week_bootstrap(dd: pd.DataFrame, fn, seed: int, n: int) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    wk = dd.index.to_period("W").astype(str).to_numpy()
    uniq = np.unique(wk)
    pos = {w: np.flatnonzero(wk == w) for w in uniq}
    vals = []
    for _ in range(n):
        b = dd.iloc[np.concatenate([pos[w] for w in rng.choice(uniq, len(uniq), replace=True)])]
        if b.after.nunique() == 2:
            vals.append(fn(b))
    lo, hi = np.nanpercentile(vals, [2.5, 97.5])
    return float(lo), float(hi)


def idle_hours(h: pd.DataFrame) -> pd.DataFrame:
    """ΔT in hours with no plate-cooler load and almost no cold-store heat, by day type and outdoor band, ±10 weeks."""
    d = h[(h.plate_kw == 0) & (h.store_product_kw < 1) & h.fit_ok & h.outdoor_temp_c.notna() & h.dt_k.notna()].copy()
    d = d[(d.plant_time >= CHANGE - pd.Timedelta(weeks=10)) & (d.plant_time < CHANGE + pd.Timedelta(weeks=10))]
    d["after"] = d.plant_time >= CHANGE
    d["daytype"] = np.where(d.sunday, "Sunday", "Mon-Sat")
    d["band"] = pd.cut(d.outdoor_temp_c, [-50, 12, 16, 20, 24, 60], labels=["<12", "12-16", "16-20", "20-24", ">24"])
    rows = []
    for (dt_, band), g in d.groupby(["daytype", "band"], observed=False):
        b, a = g[~g.after], g[g.after]
        rows.append({"daytype": dt_, "band": str(band), "hours_before": len(b),
                     "dt_before_k": b.dt_k.mean() if len(b) else np.nan, "hours_after": len(a),
                     "dt_after_k": a.dt_k.mean() if len(a) else np.nan})
    for dt_, g in d.groupby("daytype"):
        b, a = g[~g.after], g[g.after]
        rows.append({"daytype": dt_, "band": "all", "hours_before": len(b), "dt_before_k": b.dt_k.mean(),
                     "hours_after": len(a), "dt_after_k": a.dt_k.mean()})
    t = pd.DataFrame(rows)
    t["dt_change_k"] = t.dt_after_k - t.dt_before_k
    return t


def compute() -> dict:
    h = load()
    energy = json.loads((WORK / "shallows-energy-results.json").read_text())
    store_tau = energy["timing"]["selected"]["store_tau_h"]
    stuck = h.loc[h.stuck_outdoor, "plant_time"]
    variants = {("measured", "delayed"): daily(h), ("rebuilt", "delayed"): daily(h, use_rebuilt=True),
                ("measured", "same hour"): daily(h, store_col="store_product_same_hour_kw"),
                ("rebuilt", "same hour"): daily(h, use_rebuilt=True, store_col="store_product_same_hour_kw")}
    main = window(variants[("measured", "delayed")], WINDOWS_W[MAIN_WINDOW])
    q_main = with_allowance(main, 0, 0)

    raw = main.assign(q_kw_mean=q_main / main.hours, proxy=(q_main / main.hours) / main.dt_mean_k)
    raw_tab = raw.groupby("after").agg(days=("dt_mean_k", "size"), dt_mean_k=("dt_mean_k", "mean"),
                                       q_kw_mean=("q_kw_mean", "mean"), out_mean_c=("out_mean_c", "mean"),
                                       cold_share=("cold_share", "mean"), proxy_kw_per_k=("proxy", "mean")).reset_index()
    raw_tab["period"] = np.where(raw_tab.after == 1, "after 20 Jul", "before 20 Jul")

    rob = []
    for (wname, w), base, ua, method, (out_src, delay), support in product(
            WINDOWS_W.items(), BASE_KW, UA_KW_K, METHODS, variants, ["all days", "common mix range"]):
        dw = window(variants[(out_src, delay)], w)
        if support == "common mix range":
            dw = common_support(dw)
        rob.append({"window": wname, "base_kw": base, "ua_kw_per_k": ua, "method": method, "outdoor": out_src,
                    "store_delay": delay, "support": support, "days": len(dw),
                    "proxy_change_pct": effect(method, dw, with_allowance(dw, base, ua))})
    rob = pd.DataFrame(rob)

    per_method = []
    for method in METHODS:
        fn = lambda b, m=method: effect(m, b, with_allowance(b, 0, 0))
        eff = fn(main)
        ci = week_bootstrap(main, fn, SEEDS[0], N_BOOT)
        cases = rob.loc[rob.method == method, "proxy_change_pct"].to_numpy()
        seed_rows = []
        for s in SEEDS:
            ci_s = week_bootstrap(main, fn, s, N_BOOT_SEED)
            seed_rows.append({"seed": s, "lo": ci_s[0], "hi": ci_s[1], "label": method_label(eff, ci_s, cases)})
        per_method.append({"method": method, "effect_pct": eff, "ci_lo": ci[0], "ci_hi": ci[1],
                           "share_same_sign": float((np.sign(cases) == np.sign(eff)).mean()),
                           "share_inside_equiv": float((np.abs(cases) <= EQUIV_PCT).mean()),
                           "label": method_label(eff, ci, cases),
                           "seed_labels": sorted({r["label"] for r in seed_rows}), "seeds": seed_rows})
    verdict = overall_label([m["label"] for m in per_method])

    norm = raw.copy()
    norm["proxy_rel"] = norm.proxy / norm.loc[norm.after == 1, "proxy"].mean()
    wk = norm.index.to_period("W").astype(str)
    weekly = norm.groupby(wk).agg(days=("proxy_rel", "size"), proxy_rel=("proxy_rel", "mean"),
                                  dt_mean_k=("dt_mean_k", "mean"), cold_share=("cold_share", "mean")).reset_index()
    weekly.columns = ["week", "days", "proxy_rel", "dt_mean_k", "cold_share"]

    s_before, s_after = main.loc[main.after == 0, "cold_share"], main.loc[main.after == 1, "cold_share"]
    nd = window(variants[("measured", "same hour")], WINDOWS_W[MAIN_WINDOW])
    free = ols(np.log(main.dt_mean_k.to_numpy()),
               np.column_stack([np.log((q_main / main.hours).to_numpy()), np.ones(len(main))] + controls(main)
                               + [main.after.to_numpy()]))[0]
    res = {
        "constants": {"design_flow_m3_h": ph.ratings().glycol_flow_m3_h, "design_kw_per_k": ph.glycol_kw_per_k(),
                      "tank_m3": ph.ratings().tank_m3, "tank_kwh_per_k": ph.tank_storage_kwh_per_k(),
                      "store_delay_h": store_tau, "setpoint_before_c": ph.ratings().setpoint_before_c,
                      "stuck_from": str(stuck.min()), "stuck_to": str(stuck.max()),
                      "windows_w": list(WINDOWS_W.values()), "base_kw": BASE_KW, "ua_kw_per_k": UA_KW_K,
                      "n_boot": N_BOOT, "n_boot_seed": N_BOOT_SEED, "n_seeds": len(SEEDS)},
        "main": {"window": MAIN_WINDOW, "days_before": int((main.after == 0).sum()), "days_after": int((main.after == 1).sum()),
                 "storage_abs_mean_kwh": float(main.storage_kwh.abs().mean()),
                 "storage_share_pct": float(100 * main.storage_kwh.abs().mean() / main.q_kwh.mean()),
                 "fitted_offset_kw": fitted_offset_kw(main, q_main), "free_slope": float(free)},
        "per_method": per_method,
        "raw": json.loads(raw_tab.drop(columns="after").to_json(orient="records")),
        "robustness": json.loads(rob.to_json(orient="records")),
        "robust_summary": {"cases": len(rob), "min_pct": float(rob.proxy_change_pct.min()),
                           "max_pct": float(rob.proxy_change_pct.max()),
                           "share_negative": float((rob.proxy_change_pct < 0).mean()),
                           "share_inside_equiv": float((rob.proxy_change_pct.abs() <= EQUIV_PCT).mean()),
                           "no_delay_main_free_pct": effect("regression, free slope", nd, with_allowance(nd, 0, 0))},
        "mix": {"corr_all": float(norm[["proxy_rel", "cold_share"]].dropna().corr().iloc[0, 1]),
                "corr_after": float(norm.loc[norm.after == 1, ["proxy_rel", "cold_share"]].dropna().corr().iloc[0, 1]),
                "before_min": float(s_before.min()), "days_after_below_before_min": int((s_after < s_before.min()).sum())},
        "weekly": json.loads(weekly.to_json(orient="records")),
        "idle": json.loads(idle_hours(h).to_json(orient="records")),
        "verdict": verdict, "rule": {"equiv_pct": EQUIV_PCT, "agree_share": AGREE_SHARE, "min_idle_hours": MIN_IDLE_HOURS},
    }
    res["text"] = texts(res)
    return res


def texts(res: dict) -> dict:
    pm = pd.DataFrame(res["per_method"])
    rs, mx, c, m = res["robust_summary"], res["mix"], res["constants"], res["main"]
    idle = pd.DataFrame(res["idle"])
    allrows = idle[idle.band == "all"].set_index("daytype")
    sun, wd = allrows.loc["Sunday"], allrows.loc["Mon-Sat"]
    agree = len(set(pm.label)) == 1
    return {
        "headline": (f"{res['verdict']}. By method, the relative flow proxy Q/ΔT changes after 20 Jul by "
                     + "; ".join(f"{r.method} {r.effect_pct:+.1f} % ({r.ci_lo:+.1f} to {r.ci_hi:+.1f} %): {r.label}"
                                 for r in pm.itertuples())
                     + ". " + (("Every method is Inconclusive on its own." if pm.label.iloc[0] == "Inconclusive"
                                else f"All methods give {pm.label.iloc[0]}.") if agree else
                               "The methods do not agree, so under the rule the overall label is Inconclusive.")),
        "seeds": (f"Across {c['n_seeds']} bootstrap seeds ({c['n_boot_seed']} draws each), the per-method labels are: "
                  + "; ".join(f"{r.method}: {' or '.join(r.seed_labels)}" for r in pm.itertuples()) + "."),
        "robust": (f"Across {rs['cases']} robustness cases the change runs from {rs['min_pct']:+.1f} to {rs['max_pct']:+.1f} %; "
                   f"{100 * rs['share_negative']:.0f} % are negative and {100 * rs['share_inside_equiv']:.0f} % lie within "
                   f"±{res['rule']['equiv_pct']:g} %."),
        "offset": (f"The free-slope regression's slope on log load is {m['free_slope']:.2f}, below the 1 that a fixed flow "
                   f"implies; the linear model attributes that to an omitted load of about {m['fitted_offset_kw']:.0f} kW "
                   "(base and envelope gains not in Q). " + allowance_effect(res)),
        "idle": (f"Idle hours (no plate-cooler load), split by day type: Sundays {sun.dt_before_k:.3f} K before and "
                 f"{sun.dt_after_k:.3f} K after ({sun.hours_before:.0f} and {sun.hours_after:.0f} h); Mon-Sat "
                 f"{wd.dt_before_k:.3f} K before and {wd.dt_after_k:.3f} K after ({wd.hours_before:.0f} and "
                 f"{wd.hours_after:.0f} h). Pooled, the two periods would mix Sundays and weekdays in different proportions. "
                 "These hours carry only the omitted loads, so they cannot separate a flow change from a change in those loads."),
        "mix": (f"The daily proxy correlates {mx['corr_all']:+.2f} with the glass/can share across the window "
                f"({mx['corr_after']:+.2f} after 20 Jul). Two explanations are open: the load estimate may err by mix "
                "(the cold-store term is inconclusive in step 1), or the flow itself may depend on which users' valves are "
                f"open (line A vs line B). The periods also overlap thinly in mix: {mx['days_after_below_before_min']} days "
                f"after 20 Jul have a glass/can share below the lowest day before ({mx['before_min']:.2f}); the 'common mix "
                "range' cases drop them."),
        "m4_link": (f"Q does not use the electricity meter, but step 1 chose the {c['store_delay_h']:g} h cold-store delay by "
                    "fitting M4, so Q depends on M4 indirectly. With no delay (same-hour store heat) the main free-slope "
                    f"change is {rs['no_delay_main_free_pct']:+.1f} %; the no-delay cases are in the robustness grid."),
        "attribution": (f"The bypass repair and the setpoint change ({c['setpoint_before_c']:g} → {c['setpoint_before_c'] + 1:g} °C) "
                        "were made on the same morning. Whatever the verdict, a before/after difference cannot be "
                        "attributed to the repair alone."),
        "storage": (f"Tank storage from midnight to midnight averages {m['storage_abs_mean_kwh']:.1f} kWh a day in absolute "
                    f"terms, {m['storage_share_pct']:.2f} % of the daily load: the supply temperature is controlled, so the "
                    "correction is small. It is subtracted day by day."),
    }


def allowance_effect(res: dict) -> str:
    """How the median robustness effect moves from no allowance to the largest base-load allowance, per method."""
    rob = pd.DataFrame(res["robustness"])
    lo_b, hi_b = min(res["constants"]["base_kw"]), max(res["constants"]["base_kw"])
    parts = []
    for method, g in rob.groupby("method"):
        a, b = g.loc[g.base_kw == lo_b, "proxy_change_pct"].median(), g.loc[g.base_kw == hi_b, "proxy_change_pct"].median()
        parts.append(f"{method} {a:+.1f} → {b:+.1f} %")
    return (f"Median change from {lo_b:g} to {hi_b:g} kW of omitted base load: " + "; ".join(parts) + ".")


def table(rows, fmt: dict, cols: list[str] | None = None) -> str:
    df = pd.DataFrame(rows)
    cols = cols or list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df[cols].itertuples(index=False):
        out.append("| " + " | ".join(("–" if isinstance(v, float) and np.isnan(v) else fmt.get(c, "{}").format(v))
                                     for c, v in zip(cols, r)) + " |")
    return "\n".join(out)


def render(res: dict) -> str:
    c, m, tx = res["constants"], res["main"], res["text"]
    rob = pd.DataFrame(res["robustness"])
    by = rob.groupby(["method", "support"]).proxy_change_pct.agg(["min", "median", "max"]).reset_index()
    pm = pd.DataFrame(res["per_method"])
    f1 = {"min": "{:+.1f}", "median": "{:+.1f}", "max": "{:+.1f}"}
    agree_pct = f"{100 * res['rule']['agree_share']:.0f}"
    return "\n".join([
        "# Shallows, step 2: did the effective glycol flow change on 20 Jul? (A7)", "",
        "Generated by `work/shallows-a7.py`. Every number and verdict here is read from `work/shallows-a7-results.json`.", "",
        f"## Verdict: {res['verdict']}", "", tx["headline"], "",
        f"- {tx['attribution']}",
        f"- **No flow was measured.** Q/ΔT is a relative proxy, normalised to the period after the repair. The design flow "
        f"({c['design_flow_m3_h']:g} m³/h, {c['design_kw_per_k']:.2f} kW per K) is a pump-curve reference, not a measurement.",
        "- **The proxy is not read hydraulically** until the bypass route and any control changes are confirmed (section 5).", "",
        "## 1. Method", "",
        "```latex", r"Q_{removed} = \dot m\, c\, \Delta T \quad\Rightarrow\quad \text{proxy} = \frac{\bar Q_{removed}}{\overline{\Delta T}}", "```", "",
        f"- **Q:** plate-cooler heat, cold-store product heat ({c['store_delay_h']:g} h delay from step 1) and tank gain, minus "
        f"the heat stored in the {c['tank_m3']:g} m³ tank ({c['tank_kwh_per_k']:.1f} kWh per K × the change in supply "
        "temperature). " + tx["storage"],
        f"- {tx['m4_link']}",
        "- **Four matching methods:** regressions of log ΔT on log load with a free slope and with slope fixed at 1; matched "
        "cells (terciles of load, outdoor temperature and mix, by day type); and a linear model ΔT = (Q + B)/F that fits the "
        "omitted load B. Controls: outdoor temperature, glass/can share, production day, Saturday, Sunday, staffed hours.",
        f"- **Main case:** {m['window']} around 20 Jul (20 Jul dropped), outdoor as measured (stuck weeks "
        f"{c['stuck_from'][:10]} to {c['stuck_to'][:10]} drop out), no allowance: {m['days_before']} days before, "
        f"{m['days_after']} after. Bootstrap: whole weeks, {c['n_boot']} draws.",
        f"- **Verdict rule (A35).** Per method: Consistent if its 95 % range excludes 0 and at least {agree_pct} % of its "
        f"robustness cases share its sign; Not consistent if its range and at least {agree_pct} % of its cases lie within "
        f"±{res['rule']['equiv_pct']:g} %; otherwise Inconclusive. Overall: a definite label only if every method gives it. "
        "**This overall rule was amended after the step-2 review** (the first version used one method only). The rule was "
        "written in the same commit as the first results, so it cannot be shown to predate them.", "",
        "## 2. Before and after, unmatched", "",
        table(res["raw"], {"days": "{}", "dt_mean_k": "{:.3f}", "q_kw_mean": "{:.1f}", "out_mean_c": "{:.1f}",
                           "cold_share": "{:.2f}", "proxy_kw_per_k": "{:.1f}"},
              ["period", "days", "dt_mean_k", "q_kw_mean", "out_mean_c", "cold_share", "proxy_kw_per_k"]), "",
        "The periods differ in load, weather and mix; section 3 matches them.", "",
        "## 3. Matched comparison", "",
        table(pm, {"effect_pct": "{:+.1f}", "ci_lo": "{:+.1f}", "ci_hi": "{:+.1f}", "share_same_sign": "{:.2f}",
                   "share_inside_equiv": "{:.2f}"},
              ["method", "effect_pct", "ci_lo", "ci_hi", "share_same_sign", "share_inside_equiv", "label"]), "",
        tx["seeds"], "", tx["offset"], "",
        f"Robustness: windows ({', '.join(f'±{w}' for w in c['windows_w'])} weeks) × omitted base load "
        f"({', '.join(f'{b:g}' for b in c['base_kw'])} kW) × envelope UA ({', '.join(f'{u:g}' for u in c['ua_kw_per_k'])} kW/K) × "
        "method × outdoor (measured; stuck weeks rebuilt) × store delay (step 1's; same hour) × mix support (all days; "
        "common mix range). Change in the proxy, %:", "",
        table(json.loads(by.to_json(orient="records")), f1), "",
        tx["robust"], "",
        "Weekly proxy, relative to the mean after the repair (1.00 = post-repair level):", "",
        table(res["weekly"], {"days": "{}", "proxy_rel": "{:.2f}", "dt_mean_k": "{:.3f}", "cold_share": "{:.2f}"}), "",
        f"Weeks from {c['stuck_from'][:10]} to {c['stuck_to'][:10]} are missing: the outdoor sensor was stuck.", "",
        tx["mix"], "",
        "## 4. Idle hours, by day type", "",
        table(res["idle"], {"hours_before": "{:.0f}", "dt_before_k": "{:.3f}", "hours_after": "{:.0f}",
                            "dt_after_k": "{:.3f}", "dt_change_k": "{:+.3f}"}), "",
        tx["idle"], "",
        "## 5. Hydraulics: what the proxy can and cannot mean", "",
        "The glycol sensors are at the **chiller outlet (supply) and inlet (return)** (`data/README.txt`). So for the heat the "
        "chillers remove, Q/ΔT is proportional to the total glycol flow through the chillers. What a bypass would do depends "
        "on its route, which the files do not give:", "",
        "| If the bypass… | A leak would | The repair would show as |", "|---|---|---|",
        "| connects supply to return around the users | change ΔT at the chillers only if the total pump flow changed; the "
        "users get less of that flow | a change in the proxy only if total chiller flow changed |",
        "| recirculates around the chillers (outlet back to inlet) | lower the flow the users see, and shift the supply or "
        "return readings depending on where it joins relative to the sensors | a shift in ΔT at the sensors that is not a "
        "load change |",
        "| was repaired together with pump-speed, valve or balancing changes | — | any proxy change, unrelated to the leak |", "",
        "Other explanations for a ΔT difference: the omitted envelope and base loads changing between periods, load-estimate "
        "errors that differ with the mix, flow that depends on which users' valves are open, and sensor work during the repair.", "",
        "Open questions for Imre:", "",
        "1. The README places the sensors at the chiller outlet and inlet. Exactly where do they sit relative to the bypass "
        "connections?",
        "2. Does the bypass route glycol around the users, around the chillers, or both?",
        "3. Were any pump-speed, valve-control or balancing settings changed during the repair?",
        "4. Are there commissioning records or manual flow readings from before and after the repair?", "",
        "## 6. What this means for the next steps", "",
        "- Glycol ΔT is at most a loose, independent check on the load in step 3, and the flow before and after 20 Jul is "
        "treated as possibly different.",
        f"- {tx['attribution']}", ""])


def main() -> None:
    res = compute()
    RESULTS.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    (WORK / "shallows-a7.md").write_text(render(json.loads(RESULTS.read_text())) + "\n", encoding="utf-8")
    print("wrote work/shallows-a7-results.json, work/shallows-a7.md")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
