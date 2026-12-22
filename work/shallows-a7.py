"""Shallows, step 2: the A7 investigation. Did the effective glycol flow change on 20 Jul 2026?

Run from the repo root (after `make shallows-energy`):  python3 work/shallows-a7.py
Writes work/shallows-a7-results.json (every number and verdict) and work/shallows-a7.md (rendered only from it).

Physics: Q = ṁ · c · ΔT. At the same heat removed, a different ΔT = return − supply means a different effective
flow past the sensors. We have no flow meter, so Q / ΔT is used ONLY as a relative proxy, normalised to the
post-repair period, never as a measured or absolute flow. The load Q is the INDEPENDENT thermal estimate from step 1
(plate cooler, cold-store product, tank gain), never anything derived from M4.

Limits built in: the bypass repair and the setpoint change happened together, so no before/after difference can be
attributed to the repair alone; the sensor positions relative to the bypass are unknown, so the proxy is not read
hydraulically; the envelope and base loads are omitted from Q, so plausible allowances for them are tested.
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
WINDOWS_W = {"main, ±10 weeks": 10, "±6 weeks": 6}
BASE_KW = [0, 20, 40]            # omitted base load allowance, kW (pipes, fans, other): A34
UA_KW_K = [0, 0.5, 1.0]          # omitted envelope allowance, kW/K × (outdoor − 3 °C): A34
N_BOOT = 300
SEED = 20261222
RESULTS = WORK / "shallows-a7-results.json"
VERDICTS = ("Consistent", "Not consistent", "Inconclusive")
# Verdict rule, fixed before the results were seen (A35):
#   Consistent with a change in effective flow: the main case's 95 % range for the relative change excludes 0 AND
#     at least 80 % of the robustness cases agree in sign with it.
#   Not consistent: the main case's 95 % range lies wholly inside ±5 % (an equivalence bound) AND at least 80 % of
#     the robustness cases are inside ±5 % too.
#   Inconclusive: anything else.
EQUIV_PCT, AGREE_SHARE = 5.0, 0.8
MIN_IDLE_HOURS = 20              # an outdoor band counts in the idle-hour sign check only with this many hours each side


def load() -> pd.DataFrame:
    th = pd.read_csv(WORK / "shallows-thermal-hourly.csv", parse_dates=["t", "plant_time"])
    cl = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t"])
    cols = ["t", "glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l", "outdoor_rebuilt_c"]
    h = th.merge(cl[cols], on="t", how="left")
    h["dt_k"] = h.glycol_return_c - h.glycol_supply_c
    return h


def storage_kwh(supply_start_c: float, supply_end_c: float) -> float:
    """Heat stored in the glycol tank over a day: positive when the tank warmed (the chillers then removed that much
    LESS than the load). The tank is taken to sit at the supply temperature (A18)."""
    return ph.tank_storage_kwh_per_k() * (supply_end_c - supply_start_c)


def daily(h: pd.DataFrame, use_rebuilt: bool = False) -> pd.DataFrame:
    """One row per day: heat removed from the loads (kWh, independent of M4), mean ΔT, mix, weather, day type."""
    d = h[~h.fault_week & ~(h.plant_time.dt.normalize() == pd.Timestamp("2026-08-27"))].copy()
    out_c = d.outdoor_temp_c.fillna(d.outdoor_rebuilt_c) if use_rebuilt else d.outdoor_temp_c
    tank = ph.tank_gain_kw(out_c, d.glycol_supply_c.ffill())
    d["q_kw"] = d.plate_kw + d.store_product_kw + tank
    d["out_c"] = out_c
    d["cold_l"] = d[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].fillna(0).sum(axis=1)
    d["all_l"] = d[["glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l"]].fillna(0).sum(axis=1)
    d["day"] = d.plant_time.dt.normalize()
    g = d.groupby("day")
    out = pd.DataFrame({
        "hours": g.dt_k.count(), "q_kwh": g.q_kw.sum(min_count=1), "dt_mean_k": g.dt_k.mean(), "out_mean_c": g.out_c.mean(),
        "out_hours": g.out_c.count(), "excess_out_kh": g.out_c.apply(lambda v: np.maximum(0, v - ph.ratings().store_setpoint_c).sum()),
        "cold_l": g.cold_l.sum(), "all_l": g.all_l.sum(),
        "supply_first_c": g.glycol_supply_c.first(), "supply_last_c": g.glycol_supply_c.last()})
    out = out[(out.hours >= 22) & (out.out_hours >= 22)]
    out["storage_kwh"] = [storage_kwh(a, b) for a, b in zip(out.supply_first_c, out.supply_last_c)]
    out["removed_kwh"] = out.q_kwh - out.storage_kwh                 # heat the chillers had to take out that day
    out["cold_share"] = np.where(out.all_l > 0, out.cold_l / out.all_l.where(out.all_l > 0, 1), np.nan)
    out["dow"] = out.index.dayofweek
    out["after"] = (out.index >= CHANGE_DAY + pd.Timedelta("1D")).astype(float)   # 20 Jul itself is mixed: dropped
    out = out[out.index != CHANGE_DAY]
    return out


def with_allowance(dd: pd.DataFrame, base_kw: float, ua: float) -> pd.Series:
    """Daily heat removed plus an allowance for the omitted base and envelope loads (kWh)."""
    return dd.removed_kwh + base_kw * dd.hours + ua * dd.excess_out_kh


def ols(y, X):
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    return b


def regression_effect(dd: pd.DataFrame, q: pd.Series, fixed_slope: bool) -> float:
    """log ΔT = a + β log Q̄ + controls + δ·after. Then Q/ΔT changes by exp(−δ·...) at matched conditions.
    Relative proxy change (%) = 100 (exp(−δ) − 1). Fixed slope: β = 1 (ΔT ∝ Q at fixed flow)."""
    ok = (q > 0) & (dd.dt_mean_k > 0)
    d, qq = dd[ok], q[ok]
    y = np.log(d.dt_mean_k.to_numpy())
    lq = np.log((qq / d.hours).to_numpy())
    prod_day = (d.all_l > 0).to_numpy()
    share = np.nan_to_num(d.cold_share.to_numpy(), nan=0.0)
    cols = [np.ones(len(d)), d.out_mean_c.to_numpy(), share, prod_day.astype(float),
            (d.dow == 5).to_numpy().astype(float), (d.dow == 6).to_numpy().astype(float), d.after.to_numpy()]
    if fixed_slope:
        b = ols(y - lq, np.column_stack(cols))
    else:
        b = ols(y, np.column_stack([lq] + cols))
    delta = b[-1]
    return float(100 * (np.exp(-delta) - 1))


def strata_effect(dd: pd.DataFrame, q: pd.Series) -> float:
    """Coarsened matching: cells by tercile of daily load, outdoor temperature and glass/can share, and day type.
    In each cell with days on both sides: ratio of mean proxy Q̄/ΔT after to before; weighted geometric mean."""
    ok = (q > 0) & (dd.dt_mean_k > 0)
    d = dd[ok].copy()
    d["proxy"] = (q[ok] / d.hours) / d.dt_mean_k
    d["daytype"] = np.select([d.dow == 6, d.dow == 5], ["Sun", "Sat"], "Mon-Fri")
    for c, src in [("qb", q[ok] / d.hours), ("ob", d.out_mean_c), ("sb", d.cold_share.fillna(-1))]:
        d[c] = pd.qcut(src.rank(method="first"), 3, labels=False)
    num = den = 0.0
    for _, cell in d.groupby(["qb", "ob", "sb", "daytype"]):
        a, b = cell[cell.after == 1], cell[cell.after == 0]
        if len(a) and len(b):
            w = min(len(a), len(b))
            num += w * np.log(a.proxy.mean() / b.proxy.mean())
            den += w
    return float(100 * (np.exp(num / den) - 1)) if den else float("nan")


def window(dd: pd.DataFrame, weeks: int) -> pd.DataFrame:
    lo, hi = CHANGE_DAY - pd.Timedelta(weeks=weeks), CHANGE_DAY + pd.Timedelta(weeks=weeks)
    return dd[(dd.index >= lo) & (dd.index < hi)]


def week_bootstrap(dd: pd.DataFrame, fn, seed: int) -> tuple[float, float]:
    """Resample whole weeks (days within a week are correlated), recompute the effect, 95 % percentile range."""
    rng = np.random.default_rng(seed)
    wk = dd.index.to_period("W").astype(str).to_numpy()
    uniq = np.unique(wk)
    pos = {w: np.flatnonzero(wk == w) for w in uniq}
    vals = []
    for _ in range(N_BOOT):
        idx = np.concatenate([pos[w] for w in rng.choice(uniq, len(uniq), replace=True)])
        b = dd.iloc[idx]
        if b.after.nunique() < 2:
            continue
        vals.append(fn(b))
    lo, hi = np.nanpercentile(vals, [2.5, 97.5])
    return float(lo), float(hi)


def idle_hours(h: pd.DataFrame) -> pd.DataFrame:
    """A second signal that needs no load estimate: ΔT in hours with no plate-cooler load and almost no cold-store
    product heat (base and envelope loads only), by outdoor-temperature band, before vs after. Same bands, 10 weeks
    either side; stuck-sensor hours have no outdoor reading and drop out."""
    d = h[(h.plate_kw == 0) & (h.store_product_kw < 1) & h.fit_ok & h.outdoor_temp_c.notna() & h.dt_k.notna()].copy()
    d = d[(d.plant_time >= CHANGE - pd.Timedelta(weeks=10)) & (d.plant_time < CHANGE + pd.Timedelta(weeks=10))]
    d["after"] = d.plant_time >= CHANGE
    d["band"] = pd.cut(d.outdoor_temp_c, [-50, 12, 16, 20, 24, 60], labels=["<12", "12-16", "16-20", "20-24", ">24"])
    t = d.pivot_table(index="band", columns="after", values="dt_k", aggfunc=["mean", "count"], observed=False)
    t.columns = [f"{a}_{'after' if b else 'before'}" for a, b in t.columns]
    t = t.rename(columns={"mean_before": "dt_before_k", "mean_after": "dt_after_k",
                          "count_before": "hours_before", "count_after": "hours_after"}).reset_index()
    t["band"] = t["band"].astype(str)
    t["dt_change_k"] = t.dt_after_k - t.dt_before_k
    return t


def compute() -> dict:
    h = load()
    dd_all = daily(h)
    dd_reb = daily(h, use_rebuilt=True)
    main_w = WINDOWS_W["main, ±10 weeks"]
    main = window(dd_all, main_w)
    q_main = with_allowance(main, 0, 0)

    # raw before/after (no matching)
    raw = main.assign(q_kw_mean=q_main / main.hours, proxy=(q_main / main.hours) / main.dt_mean_k)
    raw_tab = raw.groupby("after").agg(days=("dt_mean_k", "size"), dt_mean_k=("dt_mean_k", "mean"),
                                       q_kw_mean=("q_kw_mean", "mean"), out_mean_c=("out_mean_c", "mean"),
                                       cold_share=("cold_share", "mean"), proxy_kw_per_k=("proxy", "mean")).reset_index()
    raw_tab["period"] = np.where(raw_tab.after == 1, "after 20 Jul", "before 20 Jul")

    eff_main = regression_effect(main, q_main, fixed_slope=False)
    ci_main = week_bootstrap(main, lambda b: regression_effect(b, with_allowance(b, 0, 0), False), SEED)
    eff_strata = strata_effect(main, q_main)
    ci_strata = week_bootstrap(main, lambda b: strata_effect(b, with_allowance(b, 0, 0)), SEED + 1)

    # robustness: allowances × windows × method × slope (+ rebuilt-outdoor days)
    rob = []
    for (wname, w), base, ua, method in product(WINDOWS_W.items(), BASE_KW, UA_KW_K,
                                                ["regression, free slope", "regression, slope 1", "matched cells"]):
        for src_name, src in [("outdoor as measured", dd_all), ("stuck weeks with rebuilt outdoor", dd_reb)]:
            dw = window(src, w)
            q = with_allowance(dw, base, ua)
            eff = (strata_effect(dw, q) if method == "matched cells" else
                   regression_effect(dw, q, fixed_slope=(method == "regression, slope 1")))
            rob.append({"window": wname, "base_kw": base, "ua_kw_per_k": ua, "method": method, "outdoor": src_name,
                        "days": len(dw), "proxy_change_pct": eff})
    rob = pd.DataFrame(rob)

    # proxy, normalised to the post-repair period (relative only)
    norm = raw.copy()
    norm["proxy_rel"] = norm.proxy / norm.loc[norm.after == 1, "proxy"].mean()
    weekly = norm.groupby(norm.index.to_period("W").astype(str)).agg(
        days=("proxy_rel", "size"), proxy_rel=("proxy_rel", "mean"), dt_mean_k=("dt_mean_k", "mean")).reset_index()
    weekly = weekly.rename(columns={"index": "week", norm.index.to_period("W").name or "week": "week"})
    weekly.columns = ["week", "days", "proxy_rel", "dt_mean_k"]

    idle = idle_hours(h)
    # does the proxy move with the product mix? (it should not, if Q were right and only flow mattered)
    mix_corr_all = float(norm[["proxy_rel", "cold_share"]].dropna().corr().iloc[0, 1])
    mix_corr_after = float(norm.loc[norm.after == 1, ["proxy_rel", "cold_share"]].dropna().corr().iloc[0, 1])

    # verdict (rule A35)
    sign_main = np.sign(eff_main)
    agree = float((np.sign(rob.proxy_change_pct) == sign_main).mean())
    inside = float((rob.proxy_change_pct.abs() <= EQUIV_PCT).mean())
    if (ci_main[0] > 0 or ci_main[1] < 0) and agree >= AGREE_SHARE:
        verdict = "Consistent"
    elif -EQUIV_PCT <= ci_main[0] and ci_main[1] <= EQUIV_PCT and inside >= AGREE_SHARE:
        verdict = "Not consistent"
    else:
        verdict = "Inconclusive"

    res = {
        "design_kw_per_k": ph.glycol_kw_per_k(), "tank_kwh_per_k": ph.tank_storage_kwh_per_k(),
        "main": {"window_weeks": main_w, "days_before": int((main.after == 0).sum()), "days_after": int((main.after == 1).sum()),
                 "regression_pct": eff_main, "regression_ci": ci_main, "strata_pct": eff_strata, "strata_ci": ci_strata,
                 "storage_abs_mean_kwh": float(main.storage_kwh.abs().mean()),
                 "storage_share_pct": float(100 * main.storage_kwh.abs().mean() / main.q_kwh.mean())},
        "raw": json.loads(raw_tab.drop(columns="after").to_json(orient="records")),
        "robustness": json.loads(rob.to_json(orient="records")),
        "robust_summary": {"cases": len(rob), "min_pct": float(rob.proxy_change_pct.min()),
                           "max_pct": float(rob.proxy_change_pct.max()), "share_same_sign": agree,
                           "share_inside_equiv": inside,
                           "share_positive": float((rob.proxy_change_pct > 0).mean())},
        "weekly": json.loads(weekly.to_json(orient="records")),
        "idle": json.loads(idle.to_json(orient="records")),
        "mix_corr_all": mix_corr_all, "mix_corr_after": mix_corr_after,
        "verdict": verdict, "rule": {"equiv_pct": EQUIV_PCT, "agree_share": AGREE_SHARE, "min_idle_hours": MIN_IDLE_HOURS},
    }
    res["text"] = texts(res)
    return res


def texts(res: dict) -> dict:
    m, rs = res["main"], res["robust_summary"]
    direction = "higher" if m["regression_pct"] > 0 else "lower"
    idle = pd.DataFrame(res["idle"]).dropna(subset=["dt_change_k"])
    n_min = res["rule"]["min_idle_hours"]
    idle = idle[(idle.hours_before >= n_min) & (idle.hours_after >= n_min)]
    idle_dir = ("higher after 20 Jul" if (idle.dt_change_k > 0).all() else "lower after 20 Jul"
                if (idle.dt_change_k < 0).all() else "higher in some bands and lower in others after 20 Jul")
    disagree = (m["strata_ci"][0] > 0 or m["strata_ci"][1] < 0) != (m["regression_ci"][0] > 0 or m["regression_ci"][1] < 0)
    return {
        "headline": (f"{res['verdict']}. At matched load, outdoor temperature, mix and day type, the relative flow proxy "
                     f"Q/ΔT is {abs(m['regression_pct']):.1f} % {direction} after 20 Jul (95 % range "
                     f"{m['regression_ci'][0]:+.1f} to {m['regression_ci'][1]:+.1f} %, week-block bootstrap). Matched cells "
                     f"give {m['strata_pct']:+.1f} % ({m['strata_ci'][0]:+.1f} to {m['strata_ci'][1]:+.1f} %). Across "
                     f"{rs['cases']} robustness cases the change runs from {rs['min_pct']:+.1f} to {rs['max_pct']:+.1f} %, "
                     f"{100 * rs['share_same_sign']:.0f} % of them with the main case's sign."),
        "idle": (f"In idle hours (no plate-cooler load), in the {len(idle)} outdoor bands with at least {n_min} hours on each "
                 f"side, ΔT is {idle_dir} (by {idle.dt_change_k.min():+.3f} to {idle.dt_change_k.max():+.3f} K). These hours "
                 "carry only the omitted base and envelope loads, so they test ΔT without the load estimate, but cannot "
                 "separate a flow change from a change in those loads."),
        "methods": (("The two matching methods disagree on whether the change differs from zero: matched cells exclude "
                     "zero, the regression does not. ") if disagree else "") +
                   ("Both point the same way" if np.sign(m["strata_pct"]) == np.sign(m["regression_pct"])
                    else "They point in opposite directions")
                   + (f", and both are within ±{2 * EQUIV_PCT:g} %." if max(abs(m["strata_pct"]), abs(m["regression_pct"])) <= 2 * EQUIV_PCT
                      else "."),
        "mix": (f"The daily proxy correlates {res['mix_corr_all']:+.2f} with the glass/can share across the window "
                f"({res['mix_corr_after']:+.2f} after 20 Jul alone)"
                + (": it is lower on PET-heavy days. If only flow mattered it would not follow the mix. More likely the load "
                   "estimate errs by mix (the cold-store term is already inconclusive in step 1), which blurs any flow signal."
                   if res["mix_corr_after"] > 0.2 else ": no clear link with the mix.")),
        "attribution": ("The bypass repair and the setpoint change (−2.0 → −1.0 °C) were made on the same morning. "
                        "Whatever the verdict, a before/after difference cannot be attributed to the repair alone."),
        "storage": (f"Tank storage over a day averages {m['storage_abs_mean_kwh']:.0f} kWh in absolute terms, "
                    f"{m['storage_share_pct']:.1f} % of the daily load; it is subtracted day by day."),
    }


def table(rows: list[dict], fmt: dict, cols: list[str] | None = None) -> str:
    df = pd.DataFrame(rows)
    cols = cols or list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df[cols].itertuples(index=False):
        out.append("| " + " | ".join(("–" if isinstance(v, float) and np.isnan(v) else fmt.get(c, "{}").format(v))
                                     for c, v in zip(cols, r)) + " |")
    return "\n".join(out)


def render(res: dict) -> str:
    m, rs, tx = res["main"], res["robust_summary"], res["text"]
    rob = pd.DataFrame(res["robustness"])
    pivot = rob.groupby(["method", "outdoor"]).proxy_change_pct.agg(["min", "median", "max"]).reset_index()
    f1 = {"min": "{:+.1f}", "median": "{:+.1f}", "max": "{:+.1f}"}
    return "\n".join([
        "# Shallows, step 2: did the effective glycol flow change on 20 Jul? (A7)", "",
        "Generated by `work/shallows-a7.py`. Every number and verdict here is read from `work/shallows-a7-results.json`.", "",
        f"## Verdict: {res['verdict']}", "", tx["headline"], "",
        f"- {tx['attribution']}",
        "- **No flow was measured.** Q/ΔT is a relative proxy, normalised to the period after the repair. The design flow "
        f"(105 m³/h, {res['design_kw_per_k']:.2f} kW per K) is a pump-curve reference, not a measurement.",
        "- **The proxy is not read hydraulically** until the sensor positions and the bypass route are confirmed "
        "(section 5).", "",
        "## 1. Method", "",
        "```latex", r"Q_{removed} = \dot m\, c\, \Delta T \quad\Rightarrow\quad \text{proxy} = \frac{\bar Q_{removed}}{\overline{\Delta T}}", "```", "",
        "- **Q is independent of M4:** plate-cooler heat, cold-store product heat (3 h delay) and tank gain from step 1, "
        f"minus the heat stored in the 60 m³ tank over each day ({res['tank_kwh_per_k']:.1f} kWh per K × the day's change "
        "in supply temperature). " + tx["storage"],
        "- **Daily, not hourly:** over a day the tank's buffering almost cancels; hourly ΔT would mix load and storage.",
        f"- **Matching:** regression of log ΔT on log load, outdoor temperature, glass/can share, production day, Saturday, "
        "Sunday and an after-20-Jul term; and, separately, matched cells (terciles of load, outdoor temperature and mix, "
        "by day type).",
        f"- **Main case:** ±{m['window_weeks']} weeks around 20 Jul (20 Jul itself dropped), outdoor as measured (the stuck "
        f"weeks drop out), no allowance for omitted loads: {m['days_before']} days before, {m['days_after']} after.",
        f"- **Verdict rule, fixed in code before the results (A35):** Consistent if the main 95 % range excludes 0 and at "
        f"least {100 * res['rule']['agree_share']:.0f} % of robustness cases share its sign; Not consistent if the main range "
        f"lies within ±{res['rule']['equiv_pct']:g} % and at least {100 * res['rule']['agree_share']:.0f} % of cases do too; "
        "otherwise Inconclusive.", "",
        "## 2. Before and after, unmatched", "",
        table(res["raw"], {"days": "{}", "dt_mean_k": "{:.3f}", "q_kw_mean": "{:.1f}", "out_mean_c": "{:.1f}",
                           "cold_share": "{:.2f}", "proxy_kw_per_k": "{:.1f}"},
              ["period", "days", "dt_mean_k", "q_kw_mean", "out_mean_c", "cold_share", "proxy_kw_per_k"]), "",
        "The two periods differ in load, weather and mix, so this table is not the answer; section 3 matches them.", "",
        "## 3. Matched comparison and robustness", "",
        tx["headline"], "", tx["methods"], "",
        f"Robustness, {rs['cases']} cases: windows (±10, ±6 weeks) × omitted base load (0, 20, 40 kW) × omitted envelope "
        "(UA 0, 0.5, 1.0 kW/K against outdoor air) × method × outdoor (measured only; stuck weeks filled with the rebuilt "
        "series). Change in the proxy after 20 Jul, %:", "",
        table(json.loads(pivot.to_json(orient="records")), f1), "",
        f"Share of cases with the main case's sign: {100 * rs['share_same_sign']:.0f} %; inside ±{res['rule']['equiv_pct']:g} %: "
        f"{100 * rs['share_inside_equiv']:.0f} %.", "",
        "Weekly proxy, relative to the mean after the repair (1.00 = post-repair level):", "",
        table(res["weekly"], {"days": "{}", "proxy_rel": "{:.2f}", "dt_mean_k": "{:.3f}"}), "",
        "Weeks 29 Jun to 19 Jul are missing: the outdoor sensor was stuck.", "",
        tx["mix"], "",
        "## 4. A signal without the load estimate: idle hours", "",
        table(res["idle"], {"dt_before_k": "{:.3f}", "dt_after_k": "{:.3f}", "hours_before": "{:.0f}",
                            "hours_after": "{:.0f}", "dt_change_k": "{:+.3f}"},
              ["band", "hours_before", "dt_before_k", "hours_after", "dt_after_k", "dt_change_k"]), "",
        tx["idle"], "",
        "## 5. Hydraulic uncertainty: what the proxy would mean depends on the piping", "",
        "| If the bypass and sensors are arranged like this | A leaking bypass would | Repair would show as |",
        "|---|---|---|",
        "| Bypass returns supply glycol to the return line **upstream of the return sensor**, around the users | mix cold "
        "supply into the measured return: smaller ΔT for the same user load | larger ΔT at the same load: proxy falls |",
        "| Sensors on the **users' side**, beyond both ends of the bypass | leave ΔT across the users as it is, but starve "
        "the users of flow | little change in ΔT at the sensors; the change is elsewhere |",
        "| Bypass routes return glycol **around the chillers** | warm the supply the chillers deliver, or change chiller "
        "flow | a shift in supply temperature or chiller ΔT, not in the users' ΔT |",
        "| Pump speed, valve or balancing settings changed in the repair | — | any of the above, unrelated to the leak |", "",
        "Alternative explanations for a ΔT difference besides flow: the omitted envelope and base loads changing between "
        "periods (summer heat after 20 Jul), errors in the load estimate that differ with the mix, sensor recalibration or "
        "replacement during the repair, and the setpoint change itself if it altered the controls.", "",
        "Open questions for Imre:", "",
        "1. Where exactly are the glycol supply and return sensors relative to the bypass?",
        "2. Does the bypass route return glycol around the users, around the chillers, or both?",
        "3. Were any pump-speed, valve-control or balancing settings changed during the repair?",
        "4. Are there commissioning records or manual flow readings from before and after the repair?", "",
        "## 6. What this means for the next steps", "",
        "- The glycol ΔT can serve as an independent load check in step 3 only within the uncertainty shown here, and "
        "the flow before and after 20 Jul is treated as possibly different.",
        f"- {tx['attribution']}", ""])


def main() -> None:
    res = compute()
    RESULTS.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    (WORK / "shallows-a7.md").write_text(render(json.loads(RESULTS.read_text())) + "\n", encoding="utf-8")
    print("wrote work/shallows-a7-results.json, work/shallows-a7.md")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
