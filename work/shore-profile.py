"""Shore, step 2: profile the raw data. Reads data/ only, changes nothing, writes work/shore-profile.md.

Run from the repo root:  python3 work/shore-profile.py
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUT = ROOT / "work" / "shore-profile.md"

DST_FORWARD = pd.Timestamp("2026-03-29")
DST_BACK = pd.Timestamp("2026-10-25")
CHANGE = pd.Timestamp("2026-07-20 06:00")
FAULT_WEEK = (pd.Timestamp("2026-11-09"), pd.Timestamp("2026-11-16"))
M4_RATED_ELEC_KW = 2 * 135  # nameplate electrical input, both chillers


def load_raw():
    loop = pd.read_csv(DATA / "bms-cooling-loop-15min.csv", parse_dates=["timestamp"])
    site = pd.read_csv(DATA / "bms-site-hourly.csv", parse_dates=["timestamp"])
    fill = pd.read_csv(DATA / "filling-hourly-by-format.csv", parse_dates=["timestamp"])
    batch = pd.read_csv(
        DATA / "batch-log.csv",
        parse_dates=["cool_start", "cooler_stopped_from", "cooler_restarted", "cool_end"],
    )
    return loop, site, fill, batch


def md_table(df: pd.DataFrame, index: bool = False, floatfmt: str = "{:.2f}") -> str:
    d = df.reset_index() if index else df.copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].map(lambda v: "" if pd.isna(v) else floatfmt.format(v))
    cols = [str(c) for c in d.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in d.itertuples(index=False):
        lines.append("| " + " | ".join(str(v) for v in row) + " |")
    return "\n".join(lines)


def time_coverage(ts: pd.Series, freq: str) -> dict:
    ts = ts.sort_values()
    full = pd.date_range(ts.min(), ts.max(), freq=freq)
    present = set(ts)
    missing = pd.DatetimeIndex([t for t in full if t not in present])
    dups = ts[ts.duplicated(keep=False)].unique()
    return {"first": ts.min(), "last": ts.max(), "rows": len(ts), "expected": len(full),
            "missing": missing, "duplicates": pd.DatetimeIndex(dups)}


def runs(missing: pd.DatetimeIndex, freq: str) -> list[tuple[pd.Timestamp, pd.Timestamp, int]]:
    """Group missing timestamps into contiguous runs: (start, end, count)."""
    if len(missing) == 0:
        return []
    step = pd.Timedelta(freq)
    out, start, prev, n = [], missing[0], missing[0], 1
    for t in missing[1:]:
        if t - prev == step:
            prev, n = t, n + 1
        else:
            out.append((start, prev, n))
            start, prev, n = t, t, 1
    out.append((start, prev, n))
    return out


def coverage_section(name: str, cov: dict, freq: str) -> list[str]:
    s = [f"### {name}",
         f"- {cov['first']} to {cov['last']}: {cov['rows']} rows, {cov['expected']} expected on a regular {freq} grid.",
         f"- Duplicated timestamps: {len(cov['duplicates'])} "
         + (f"({', '.join(str(t) for t in cov['duplicates'][:8])})" if len(cov['duplicates']) else "")]
    r = runs(cov["missing"], freq)
    s.append(f"- Missing timestamps: {len(cov['missing'])} in {len(r)} run(s):")
    for a, b, n in r[:15]:
        s.append(f"  - {a} to {b} ({n})")
    return s


def stuck_runs(x: pd.Series, ts: pd.Series, min_len: int) -> pd.DataFrame:
    """Runs of identical consecutive values at least min_len long."""
    grp = (x != x.shift()).cumsum()
    g = pd.DataFrame({"v": x, "t": ts, "g": grp}).groupby("g")
    r = g.agg(start=("t", "first"), end=("t", "last"), value=("v", "first"), n=("v", "size"))
    return r[r.n >= min_len].reset_index(drop=True)


def spikes(x: pd.Series, ts: pd.Series, k: float = 6.0) -> pd.DataFrame:
    """Points far from a centred rolling median (robust z > k, using MAD)."""
    med = x.rolling(9, center=True, min_periods=3).median()
    dev = (x - med).abs()
    mad = dev.rolling(97, center=True, min_periods=10).median() * 1.4826
    z = dev / mad.replace(0, np.nan)
    m = z > k
    return pd.DataFrame({"timestamp": ts[m], "value": x[m], "rolling_median": med[m], "robust_z": z[m]})


def detail_sections(loop, site, fill, batch) -> list[str]:
    """Appendix: the detailed checks, section by section."""
    fmt_cols = [c for c in fill.columns if c.endswith("_l")]
    fill["litres_total"] = fill[fmt_cols].sum(axis=1)
    rep: list[str] = []

    # 1. Time coverage --------------------------------------------------------------------------
    rep += ["## A1. Time coverage", ""]
    rep += coverage_section("bms-cooling-loop-15min.csv", time_coverage(loop.timestamp, "15min"), "15min")
    for name, df in [("bms-site-hourly.csv", site), ("filling-hourly-by-format.csv", fill)]:
        rep += coverage_section(name, time_coverage(df.timestamp, "1h"), "1h")
    rep += ["",
            f"DST check: clock forward on {DST_FORWARD.date()} (02:00-02:59 should not exist), back on "
            f"{DST_BACK.date()} (02:00-02:59 should appear twice).", ""]
    for name, df in [("loop", loop), ("site", site), ("fill", fill)]:
        fwd = df[(df.timestamp >= DST_FORWARD + pd.Timedelta("2h")) & (df.timestamp < DST_FORWARD + pd.Timedelta("3h"))]
        back = df[(df.timestamp >= DST_BACK + pd.Timedelta("2h")) & (df.timestamp < DST_BACK + pd.Timedelta("3h"))]
        rep.append(f"- {name}: rows in 29 Mar 02:00-02:59 = {len(fwd)}; rows in 25 Oct 02:00-02:59 = {len(back)}")
    rep.append("")

    # 2. Value ranges ---------------------------------------------------------------------------
    rep += ["## A2. Value ranges", ""]
    num = pd.concat([loop.drop(columns="timestamp").describe().T,
                     site.drop(columns="timestamp").describe().T,
                     fill.drop(columns="timestamp").describe().T])
    rep += [md_table(num[["count", "mean", "std", "min", "50%", "max"]], index=True), ""]
    over = loop[loop.chillers_kw > M4_RATED_ELEC_KW]
    rep.append(f"- M4 above the 2 × 135 = {M4_RATED_ELEC_KW} kW nameplate electrical input: {len(over)} rows.")
    neg_dt = loop[loop.glycol_return_c < loop.glycol_supply_c]
    rep.append(f"- Glycol return colder than supply (heat flowing the wrong way): {len(neg_dt)} rows "
               f"({100 * len(neg_dt) / len(loop):.1f} %); most negative return − supply = "
               f"{(loop.glycol_return_c - loop.glycol_supply_c).min():.2f} K.")
    rep.append(f"- Cold store above 4 °C: {int((site.cold_store_c > 4).sum())} hours; above 5 °C: "
               f"{int((site.cold_store_c > 5).sum())} hours.")
    cs = site.assign(m=site.timestamp.dt.to_period("M")).groupby("m").cold_store_c.agg(
        hours_above_4c=lambda v: int((v > 4).sum()), max_c="max")
    rep += ["", "Cold store by month:", "", md_table(cs, index=True), ""]
    rep.append("")

    # 3. Stuck sensors and spikes ---------------------------------------------------------------
    rep += ["## A3. Stuck values and spikes", ""]
    for col, n in [("chillers_kw", 8), ("glycol_supply_c", 16), ("glycol_return_c", 16)]:
        st = stuck_runs(loop[col], loop.timestamp, n)
        rep.append(f"- `{col}`: {len(st)} runs of ≥{n} identical 15-min readings (≥{n / 4:.0f} h).")
        if len(st):
            rep += ["", md_table(st.sort_values("n", ascending=False).head(10)), ""]
    for col, n in [("outdoor_temp_c", 6), ("cold_store_c", 12), ("site_elec_kwh", 4)]:
        st = stuck_runs(site[col], site.timestamp, n)
        rep.append(f"- `{col}`: {len(st)} runs of ≥{n} identical hourly readings.")
        if len(st):
            rep += ["", md_table(st.sort_values("n", ascending=False).head(10)), ""]
    sp = spikes(loop.chillers_kw, loop.timestamp)
    rep.append(f"- `chillers_kw` spikes (robust z > 6 against a 2-hour rolling median): {len(sp)}. "
               "Caveat: M4 steps up and down with each batch on the plate cooler, so this test flags normal "
               "operation; it is not evidence of bad data. The cleaning step needs a physics-based check instead.")
    if len(sp):
        rep += ["", md_table(sp.head(15)), ""]
    rep.append("")

    # 4. Calendar ------------------------------------------------------------------------------
    rep += ["## A4. Calendar: Sundays, the 20 Jul change, the November fault", ""]
    fill["dow"] = fill.timestamp.dt.dayofweek
    sun_l = fill.loc[fill.dow == 6, "litres_total"].sum()
    rep.append(f"- Litres packed on Sundays: {sun_l:,.0f} (plant is closed on Sundays).")
    loop["date"] = loop.timestamp.dt.normalize()
    daily = loop.groupby("date").agg(m4_kwh=("chillers_kw", lambda v: v.sum() * 0.25),
                                     supply_c=("glycol_supply_c", "median"))
    daily["dow"] = daily.index.dayofweek
    sun_kwh = daily.loc[daily.dow == 6, "m4_kwh"]
    rep.append(f"- M4 on Sundays: median {sun_kwh.median():.0f} kWh/day (range {sun_kwh.min():.0f}-{sun_kwh.max():.0f}); "
               f"chillers run for the cold store even when the plant is closed.")
    pre = daily[(daily.index >= CHANGE.normalize() - pd.Timedelta("14D")) & (daily.index < CHANGE.normalize())]
    post = daily[(daily.index > CHANGE.normalize()) & (daily.index <= CHANGE.normalize() + pd.Timedelta("14D"))]
    rep.append(f"- Glycol supply, daily median: {pre.supply_c.median():.2f} °C in the 2 weeks before 20 Jul, "
               f"{post.supply_c.median():.2f} °C in the 2 weeks after (setpoint −2.0 → −1.0 °C).")
    sp_change = loop.groupby(loop.timestamp.dt.to_period("M")).glycol_supply_c.median()
    rep += ["", "Glycol supply median by month (°C):", "",
            md_table(sp_change.rename("glycol_supply_c").to_frame(), index=True), ""]
    fw = daily[(daily.index >= FAULT_WEEK[0]) & (daily.index < FAULT_WEEK[1])]
    around = daily[(daily.index >= FAULT_WEEK[0] - pd.Timedelta("14D")) & (daily.index < FAULT_WEEK[0])]
    rep.append(f"- Fault week (9-15 Nov): M4 median {fw.m4_kwh.median():.0f} kWh/day vs {around.m4_kwh.median():.0f} "
               f"in the 2 weeks before; glycol supply median {fw.supply_c.median():.2f} °C vs "
               f"{around.supply_c.median():.2f} °C.")
    rep.append("")

    # 5. Monthly picture ------------------------------------------------------------------------
    rep += ["## A5. Monthly picture", ""]
    loop_h = loop.set_index("timestamp").chillers_kw.resample("1h").mean().rename("m4_kwh")
    s = site.drop_duplicates("timestamp").set_index("timestamp")
    f = fill.drop_duplicates("timestamp").set_index("timestamp")
    h = pd.concat([loop_h, s[["site_elec_kwh", "outdoor_temp_c"]], f[fmt_cols + ["litres_total"]]], axis=1)
    month = h.groupby(h.index.to_period("M")).agg(
        m4_mwh=("m4_kwh", lambda v: v.sum() / 1000), site_mwh=("site_elec_kwh", lambda v: v.sum() / 1000),
        outdoor_c=("outdoor_temp_c", "mean"), litres_k=("litres_total", lambda v: v.sum() / 1000),
        glass_k=("glass_330ml_l", lambda v: v.sum() / 1000), cans_k=("can_330ml_l", lambda v: v.sum() / 1000),
        can500_k=("can_500ml_l", lambda v: v.sum() / 1000),
        pet_k=("pet_1l_l", lambda v: v.sum() / 1000), pet15_k=("pet_1_5l_l", lambda v: v.sum() / 1000))
    month["m4_share_of_site_pct"] = 100 * month.m4_mwh / month.site_mwh
    month["cold_fill_share_pct"] = 100 * (month.glass_k + month.cans_k + month.can500_k) / month.litres_k
    rep += [md_table(month, index=True, floatfmt="{:.1f}"), "",
            "`cold_fill_share_pct` = glass and can (cooled to 2 °C) as a share of all litres; PET is cooled only to 18 °C.",
            ""]
    bad = h[h.m4_kwh > h.site_elec_kwh]
    rep.append(f"- Hours where M4 exceeds the whole-site meter: {len(bad)}.")
    rep.append("")

    # 6. Production records agree? ------------------------------------------------------------
    rep += ["## A6. Do the production records agree?", ""]
    bf = batch.copy()
    bf["date"] = bf.cool_start.dt.normalize()
    by_day_batch = bf.groupby("date").litres.sum()
    by_day_fill = fill.groupby(fill.timestamp.dt.normalize()).litres_total.sum()
    both = pd.concat([by_day_batch.rename("batch_l"), by_day_fill.rename("filled_l")], axis=1, sort=True).fillna(0)
    m = both.resample("MS").sum()
    m["batch_minus_filled_pct"] = 100 * (m.batch_l - m.filled_l) / m.filled_l.replace(0, np.nan)
    rep += ["Monthly litres: batches cooled (batch-log) vs litres packed (filling):", "",
            md_table(m, index=True, floatfmt="{:.0f}"), ""]
    fmt_map = {"330 ml glass": "glass_330ml_l", "330 ml can": "can_330ml_l", "500 ml can": "can_500ml_l",
               "1 l PET": "pet_1l_l", "1.5 l PET": "pet_1_5l_l"}
    rep.append(f"- Pack formats in batch-log: {sorted(batch.pack_format.unique())}; unmapped: "
               f"{sorted(set(batch.pack_format) - set(fmt_map))}.")
    cap = {"glass_330ml_l": 4000, "can_330ml_l": 4000, "can_500ml_l": 4000, "pet_1l_l": 5000, "pet_1_5l_l": 5000}
    lineA = fill[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].sum(axis=1)
    lineB = fill[["pet_1l_l", "pet_1_5l_l"]].sum(axis=1)
    rep.append(f"- Hours with line A above the 4,000 L/h pasteuriser limit: {int((lineA > 4000).sum())}; "
               f"line B above 5,000 L/h: {int((lineB > 5000).sum())}.")
    rep.append(f"- Hours with more than one format on the same line: line A {int(((fill[['glass_330ml_l','can_330ml_l','can_500ml_l']] > 0).sum(axis=1) > 1).sum())}, "
               f"line B {int(((fill[['pet_1l_l','pet_1_5l_l']] > 0).sum(axis=1) > 1).sum())}.")
    rep.append("")

    # 7. Batch log -----------------------------------------------------------------------------
    rep += ["## A7. Batch log (plate cooler)", ""]
    stop_h = ((bf.cooler_restarted - bf.cooler_stopped_from).dt.total_seconds() / 3600).fillna(0)
    bf["run_h"] = (bf.cool_end - bf.cool_start).dt.total_seconds() / 3600 - stop_h
    bf["l_per_h"] = bf.litres / bf.run_h
    rep.append(f"- Batches: {len(bf)}, {bf.cool_start.min()} to {bf.cool_end.max()}; with a night/weekend stop: "
               f"{int(batch.cooler_stopped_from.notna().sum())}.")
    rep.append(f"- cool_end before cool_start: {int((bf.cool_end < bf.cool_start).sum())}; "
               f"restart before stop: {int((bf.cooler_restarted < bf.cooler_stopped_from).sum())}; "
               f"stop outside the batch: {int(((bf.cooler_stopped_from < bf.cool_start) | (bf.cooler_restarted > bf.cool_end)).sum())}.")
    rep.append(f"- Plate cooler rate (L/h of cooling time): median {bf.l_per_h.median():,.0f}, "
               f"5-95 % {bf.l_per_h.quantile(.05):,.0f}-{bf.l_per_h.quantile(.95):,.0f}, max {bf.l_per_h.max():,.0f} "
               f"(limit 14,000 L/h). Above the limit: {int((bf.l_per_h > 14000).sum())}.")
    rate = bf.groupby("pack_format").l_per_h.median().rename("median_l_per_h").to_frame()
    rep += ["", md_table(rate, index=True, floatfmt="{:,.0f}"), ""]
    ov = bf.sort_values("cool_start")
    overlap = (ov.cool_start.values[1:] < ov.cool_end.values[:-1]).sum()
    rep.append(f"- Batches whose cooling overlaps the previous batch: {int(overlap)} (one plate cooler).")
    outside = bf[(bf.cool_start.dt.hour < 6) | (bf.cool_start.dt.hour >= 22)]
    rep.append(f"- Batches starting outside 06:00-22:00 staffing: {len(outside)}.")
    rep.append("")

    # 8. Clock alignment between systems --------------------------------------------------------
    rep += ["## A8. Clock alignment: BMS vs production", "",
            "Cross-correlation of hourly M4 with hourly plate-cooler load (litres being cooled in each hour, "
            "spread evenly over the batch's running time). A peak away from lag 0 would mean the two clocks differ.",
            ""]
    idx = pd.date_range(loop.timestamp.min().floor("h"), loop.timestamp.max().floor("h"), freq="1h")
    load = pd.Series(0.0, index=idx)
    for r in bf.itertuples():
        segs = [(r.cool_start, r.cool_end)]
        if pd.notna(r.cooler_stopped_from):
            segs = [(r.cool_start, r.cooler_stopped_from), (r.cooler_restarted, r.cool_end)]
        if r.run_h <= 0:
            continue
        rate_l_per_min = r.litres / (r.run_h * 60)
        for a, b in segs:
            mins = pd.date_range(a, b, freq="1min", inclusive="left")
            if len(mins):
                load = load.add(pd.Series(rate_l_per_min, index=mins).resample("1h").sum(), fill_value=0)
    m4h = loop_h.reindex(idx)
    rows = []
    for period, (a, b) in {"Dec-Mar (winter time)": ("2025-12-01", "2026-03-28"),
                           "Apr-Oct (summer time)": ("2026-03-30", "2026-10-24"),
                           "Nov (winter time)": ("2026-10-26", "2026-11-30")}.items():
        sl = slice(a, b)
        x, y = m4h[sl], load.reindex(idx)[sl]
        for lag in range(-3, 4):
            rows.append({"period": period, "lag_h": lag, "corr": x.corr(y.shift(lag))})
    cc = pd.DataFrame(rows).pivot(index="lag_h", columns="period", values="corr")
    rep += [md_table(cc, index=True, floatfmt="{:.3f}"), "",
            "Positive lag = production series moved later. The best lag per period is the row with the highest value.",
            ""]

    return rep


# ------------------------------------------------------------------------------------------------
# Overview, key findings and correlation -> causality (the main part of the report)
# ------------------------------------------------------------------------------------------------
STUCK = (pd.Timestamp("2026-06-29 03:00"), pd.Timestamp("2026-07-19 13:00"))
CP_DRINK = 4.0          # kJ/(L·K), ratings sheet
T_IN, T_OUT_COLD, T_OUT_PET = 32.0, 2.0, 18.0
CP_GLASS, CP_CAN = 4.5, 4.05   # kJ/(L·K) drink + container
T_STORE_IN, T_STORE = 30.0, 3.0
GLYCOL_KW_PER_K = 105 * 1000 / 3600 * 1.03 * 3.6   # design flow x density x cp, kW per K of return - supply
COLD_FORMATS = ("330 ml glass", "330 ml can", "500 ml can")


def prepare(loop, site, fill, batch) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hourly and daily tables on the plant clock, with physics estimates of the cooling heat.
    The doubled hour of 25 Oct is averaged into one hour here (profile only, not the cleaning)."""
    lp = loop.set_index("timestamp")
    h = lp[["chillers_kw", "glycol_supply_c", "glycol_return_c"]].groupby(level=0).mean().resample("1h").mean()
    h = h.rename(columns={"chillers_kw": "m4_kw"})
    s = site.groupby("timestamp").mean(numeric_only=True)
    f = fill.groupby("timestamp").mean(numeric_only=True)
    h = h.join(s, how="outer").join(f, how="outer")
    h["outdoor_raw_c"] = h.outdoor_temp_c
    h["stuck_outdoor"] = (h.index >= STUCK[0]) & (h.index <= STUCK[1])
    h.loc[h.stuck_outdoor, "outdoor_temp_c"] = np.nan
    h["coldfill_l"] = h[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].sum(axis=1)
    h["pet_l"] = h[["pet_1l_l", "pet_1_5l_l"]].sum(axis=1)
    h["litres_total"] = h.coldfill_l + h.pet_l
    # plate cooler heat, spread over each batch's running minutes
    plate = pd.Series(0.0, index=h.index)
    for r in batch.itertuples():
        dT = T_IN - (T_OUT_COLD if r.pack_format in COLD_FORMATS else T_OUT_PET)
        segs = [(r.cool_start, r.cool_end)]
        if pd.notna(r.cooler_stopped_from):
            segs = [(r.cool_start, r.cooler_stopped_from), (r.cooler_restarted, r.cool_end)]
        mins = pd.DatetimeIndex(np.concatenate([pd.date_range(a, b, freq="1min", inclusive="left").values for a, b in segs]))
        if len(mins) == 0:
            continue
        kwh = r.litres * CP_DRINK * dT / 3600
        plate = plate.add(pd.Series(kwh / len(mins), index=mins).resample("1h").sum(), fill_value=0)
    h["plate_heat_kwh"] = plate.reindex(h.index).fillna(0)
    # cold store: 330 ml glass and 330 ml can only (ratings sheet: "Cold store holds"); in at ~30 °C, cooled to
    # ~3 °C; heat booked in the hour packed (A6). 500 ml can is cooled to 2 °C on the plate but not stored cold.
    h["store_heat_kwh"] = (h.glass_330ml_l * CP_GLASS + h.can_330ml_l * CP_CAN) \
        * (T_STORE_IN - T_STORE) / 3600
    h["heat_kwh"] = h.plate_heat_kwh + h.store_heat_kwh
    h["glycol_dt_k"] = h.glycol_return_c - h.glycol_supply_c
    h["glycol_cooling_kw"] = GLYCOL_KW_PER_K * h.glycol_dt_k
    h["fault_week"] = (h.index >= FAULT_WEEK[0]) & (h.index < FAULT_WEEK[1])
    h["sunday"] = h.index.dayofweek == 6
    h["after_change"] = h.index >= CHANGE
    d = h.groupby(h.index.normalize()).agg(
        m4_kwh=("m4_kw", "sum"), heat_kwh=("heat_kwh", "sum"), plate_heat_kwh=("plate_heat_kwh", "sum"),
        store_heat_kwh=("store_heat_kwh", "sum"), coldfill_l=("coldfill_l", "sum"), pet_l=("pet_l", "sum"),
        litres_total=("litres_total", "sum"), outdoor_c=("outdoor_temp_c", "mean"),
        stuck_hours=("stuck_outdoor", "sum"), glycol_supply_c=("glycol_supply_c", "mean"),
        glycol_cooling_kwh=("glycol_cooling_kw", "sum"), m4_hours=("m4_kw", "count"))
    d.loc[d.stuck_hours > 0, "outdoor_c"] = np.nan
    d = d[d.m4_hours >= 23]                       # full days only (drops 11 Feb, the DST days keep 23/25)
    d["fault_week"] = (d.index >= FAULT_WEEK[0]) & (d.index < FAULT_WEEK[1])
    d["sunday"] = d.index.dayofweek == 6
    d["production_day"] = d.litres_total > 0
    return h, d


def ols(y: pd.Series, X: pd.DataFrame) -> tuple[pd.Series, pd.Series, float, int]:
    """Least squares with an intercept: coefficients, standard errors, R², n."""
    m = pd.concat([y, X], axis=1).dropna()
    yy, XX = m.iloc[:, 0].to_numpy(), np.column_stack([np.ones(len(m)), m.iloc[:, 1:].to_numpy()])
    beta, *_ = np.linalg.lstsq(XX, yy, rcond=None)
    res = yy - XX @ beta
    sigma2 = res @ res / (len(yy) - XX.shape[1])
    se = np.sqrt(np.diag(sigma2 * np.linalg.inv(XX.T @ XX)))
    names = ["intercept"] + list(X.columns)
    r2 = 1 - (res @ res) / ((yy - yy.mean()) @ (yy - yy.mean()))
    return pd.Series(beta, names), pd.Series(se, names), float(r2), len(yy)


def overview_section(loop, site, fill, batch) -> list[str]:
    files = pd.DataFrame([
        ["bms-cooling-loop-15min.csv", "BMS", "15 min", len(loop), "timestamp",
         "chillers_kw (M4, kW average over the 15 min); glycol_supply_c, glycol_return_c (°C, spot reading)"],
        ["bms-site-hourly.csv", "BMS", "1 h", len(site), "timestamp",
         "site_elec_kwh (kWh in the hour); outdoor_temp_c, outdoor_rh_pct, solar_w_m2, cold_store_c (hourly mean)"],
        ["filling-hourly-by-format.csv", "Production", "1 h", len(fill), "timestamp",
         "litres packed per format: glass_330ml_l, can_330ml_l, can_500ml_l (line A); pet_1l_l, pet_1_5l_l (line B)"],
        ["batch-log.csv", "Production", "1 row per batch", len(batch), "batch",
         "product, pack_format, litres; cool_start, cooler_stopped_from, cooler_restarted, cool_end (plate cooler)"],
        ["equipment-ratings.xlsx", "Imre's file", "sheets", 3, "-",
         "Cooling (chillers, glycol, cold store, tank), Tanks and lines (fillers, pasteurisers), Read me"],
        ["unseen-day/*", "Inputs for 27 Aug", "1 h / batch", "-", "timestamp",
         "weather, Nell's plan (filling by hour and batch, cooling batches), prices, planning note"],
        ["assistant-pilot/*", "Pilot", "-", "-", "-", "cooling_model.py, accuracy report, saving note"],
    ], columns=["file", "source", "grain", "rows", "key", "columns (units)"])
    return ["## 1. Data structure", "",
            f"All times are the plant clock (DST forward {DST_FORWARD.date()}, back {DST_BACK.date()}). "
            "Period: 1 Dec 2025 to 30 Nov 2026, with Thu 27 Aug 2026 withheld.", "",
            md_table(files), "",
            "How the files join:", "",
            "```mermaid",
            "flowchart LR",
            "  L[bms-cooling-loop 15 min<br/>M4 kW, glycol °C] -- mean per hour --> H((hourly table<br/>key: timestamp))",
            "  S[bms-site hourly<br/>site kWh, weather, cold store] --> H",
            "  F[filling hourly<br/>litres by format] --> H",
            "  B[batch-log<br/>cooling intervals] -- spread over running minutes --> H",
            "  R[equipment-ratings] -. constants .-> P[physics estimates<br/>heat kWh, capacity]",
            "  P --> H",
            "```", "",
            "Two time grains, two systems (BMS and production). The batch log is joined by its cooling intervals, "
            "not by a timestamp; a batch stopped overnight has two intervals.", ""]


def findings_section(loop, site, fill, batch, h, d) -> list[str]:
    rep = ["## 2. Key findings, with evidence", ""]

    # K1 stuck outdoor sensor
    w = site.set_index("timestamp").outdoor_temp_c
    win = pd.DataFrame({
        "period": ["3 weeks before", "stuck window", "3 weeks after"],
        "from": [STUCK[0] - pd.Timedelta("21D"), STUCK[0], STUCK[1] + pd.Timedelta("1h")],
        "to": [STUCK[0] - pd.Timedelta("1h"), STUCK[1], STUCK[1] + pd.Timedelta("21D")]})
    rows = []
    for r in win.itertuples():
        x = w[r._2:r.to]
        rows.append([r.period, str(r._2), str(r.to), len(x), x.nunique(), x.min(), x.max(), x.std()])
    t = pd.DataFrame(rows, columns=["period", "from", "to", "hours", "distinct values", "min °C", "max °C", "std °C"])
    rep += [f"### K1. The outdoor temperature sensor was stuck for {int(h.stuck_outdoor.sum())} hours, just before the 20 Jul change",
            "", md_table(t, floatfmt="{:.1f}"), "",
            "First rows of the window: the value stops moving at 03:00 and stays there day and night.", "",
            md_table(site[(site.timestamp >= STUCK[0] - pd.Timedelta("3h")) & (site.timestamp <= STUCK[0] + pd.Timedelta("3h"))]
                     [["timestamp", "outdoor_temp_c", "solar_w_m2", "outdoor_rh_pct"]], floatfmt="{:.1f}"), "",
            "Why it matters: any weather-normalised \"before\" period loses its last three summer weeks.", ""]

    # K2 mix shift
    hm = h[~h.fault_week].copy()
    mm = hm.groupby(hm.index.to_period("M")).agg(
        coldfill_kl=("coldfill_l", lambda v: v.sum() / 1000), pet_kl=("pet_l", lambda v: v.sum() / 1000),
        heat_mwh=("heat_kwh", lambda v: v.sum() / 1000), m4_mwh=("m4_kw", lambda v: v.sum() / 1000),
        outdoor_c=("outdoor_raw_c", "mean"))
    mm["coldfill_share_pct"] = 100 * mm.coldfill_kl / (mm.coldfill_kl + mm.pet_kl)
    mm = mm.loc["2026-05":"2026-10"]
    wk = hm.loc["2026-06-01":"2026-09-27"]
    wk = wk.groupby(wk.index.to_period("W-SUN")).agg(
        coldfill_kl=("coldfill_l", lambda v: v.sum() / 1000), pet_kl=("pet_l", lambda v: v.sum() / 1000),
        heat_mwh=("heat_kwh", lambda v: v.sum() / 1000), m4_mwh=("m4_kw", lambda v: v.sum() / 1000))
    wk["coldfill_share_pct"] = 100 * wk.coldfill_kl / (wk.coldfill_kl + wk.pet_kl)
    wk.index = [f"week to {p.end_time.date()}" for p in wk.index]
    rep += ["### K2. The product mix changed in August, not September",
            "", md_table(mm, index=True, floatfmt="{:.1f}"), "",
            "`coldfill` = glass and can (cooled 32 → 2 °C); 330 ml glass and 330 ml can are then cooled again in the "
            "cold store, 30 → 3 °C. PET is cooled only 32 → 18 °C. `heat_mwh` is the physics estimate of the cooling heat "
            "from production (plate cooler + cold store), from the batch log and the ratings sheet. Outdoor °C for July "
            "includes the stuck 16.5 °C readings.", "",
            "Week by week, June to September:", "", md_table(wk, index=True, floatfmt="{:.1f}"), "",
            "July's monthly share is pulled down by one PET-heavy week (to 12 Jul); the weeks around 20 Jul were "
            "glass/can-heavy. The move to PET starts in mid-August, and September swings from week to week. The week to 30 Aug lacks the withheld 27 Aug.", "",
            "Why it matters: the energy engineer's before/after (June–July vs August–September) assumes the same mix. "
            "It is not the same, so part of the drop is less cooling work, not better cooling.", ""]

    # K3 ratings
    rat = pd.read_excel(DATA / "equipment-ratings.xlsx", "Cooling")
    keep = ["Chiller rated electrical input, each", "Chiller rated cooling capacity, each",
            "Capacity change with outdoor air", "Chiller EER at rating point (35 °C air)",
            "Chiller input with colder glycol", "Chillers, least stable output (both on)"]
    rep += ["### K3. 135 kW is each chiller's electrical input; cooling capacity is 340 kW each",
            "", md_table(rat[rat.Item.isin(keep)]), "",
            "Why it matters: the product engineer used 2 × 135 = 270 kW as cooling, so his 8,100 L/h limit is too low. "
            "The datasheet also gives about 3 % less electricity per 1 °C warmer leaving glycol, so the +1 °C setpoint "
            "alone is worth about 3 %, not a third. The bypass-valve repair on the same morning could add to that; the "
            "datasheet cannot say how much, so the data must (Deep water).", ""]

    # K4 cold store
    cs = h[["cold_store_c", "coldfill_l", "sunday", "fault_week"]].dropna(subset=["cold_store_c"])
    cs = cs[~cs.fault_week]
    hour = cs.index.hour
    grp = np.select([cs.sunday, (hour >= 6) & (hour < 22) & (cs.coldfill_l > 0),
                     (hour >= 6) & (hour < 22) & (cs.coldfill_l == 0)],
                    ["Sunday (closed)", "06-22, glass/can being packed", "06-22, no glass/can packed"],
                    "Mon-Sat night (22-06)")
    t = cs.groupby(grp).cold_store_c.agg(hours="size", mean_c="mean", share_above_4c=lambda v: 100 * (v > 4).mean(),
                                         max_c="max")
    rep += [f"### K4. The cold store is above 4 °C for {int((site.cold_store_c > 4).sum())} hours a year, "
            "mostly while glass and can are packed", "",
            md_table(t, index=True, floatfmt="{:.1f}"), "",
            f"The readings bunch at 4.4 °C: {int((site.cold_store_c == 4.4).sum())} hours at exactly 4.4 °C and "
            f"{int((site.cold_store_c > 4.4).sum())} above it, all of those in "
            f"{', '.join(sorted(site.loc[site.cold_store_c > 4.4, 'timestamp'].dt.strftime('%b').unique()))}. "
            "That looks like a control limit or alarm band holding the air at 4.4 °C; worth asking Greta or Imre.", "",
            "Why it matters: Greta's limit is \"4 °C or below, at all times\". The data says this limit is broken in normal "
            "operation, so a plan that must keep it may be infeasible. This needs a decision before Open sea.", ""]

    # K5 gaps and fault
    cov = time_coverage(loop.timestamp, "15min")
    g = pd.DataFrame(runs(cov["missing"], "15min"), columns=["first missing", "last missing", "readings"])
    g["reason"] = ["BMS gap (unexplained)", "DST: clock forward (expected)", "unseen day, withheld (expected)"][:len(g)]
    fw = d[(d.index >= FAULT_WEEK[0] - pd.Timedelta("7D")) & (d.index < FAULT_WEEK[1] + pd.Timedelta("7D"))]
    fw = fw[["m4_kwh", "glycol_supply_c", "heat_kwh", "fault_week"]]
    rep += ["### K5. Gaps and the November fault", "", md_table(g), "",
            "Daily values around the fault week: glycol supply rises to about 0 °C while the chillers deliver less.", "",
            md_table(fw, index=True, floatfmt="{:.1f}"), ""]
    return rep


def causality_section(h, d) -> list[str]:
    rep = ["## 3. From correlation to causality", "",
           "Step 1 lists what moves with the chiller meter M4. Step 2 draws what physics says causes what. "
           "Step 3 tests the diagram against the data. Step 4 says what each stage may and may not use.", ""]

    # step 1: correlations
    base = h[~h.fault_week]
    cols = {"outdoor_temp_c": "outdoor temperature", "solar_w_m2": "solar", "litres_total": "litres packed (all)",
            "coldfill_l": "glass + can litres", "pet_l": "PET litres", "plate_heat_kwh": "plate cooler heat (physics)",
            "store_heat_kwh": "cold store product heat (physics)", "heat_kwh": "total production heat (physics)",
            "glycol_supply_c": "glycol supply °C", "glycol_return_c": "glycol return °C", "glycol_dt_k": "glycol return − supply"}
    dd = d[~d.fault_week].rename(columns={"outdoor_c": "outdoor_temp_c"})
    rows = []
    for c, label in cols.items():
        rh = base.m4_kw.corr(base[c])
        rd = dd.m4_kwh.corr(dd[c]) if c in dd else np.nan
        rows.append([label, rh, rd])
    t = pd.DataFrame(rows, columns=["candidate driver", "r with M4, hourly", "r with M4, daily"])
    rep += ["### Step 1. What moves with M4 (correlation only)", "", md_table(t, floatfmt="{:.2f}"), "",
            "Fault week excluded; outdoor temperature excludes the stuck window; blank = not computed daily. Correlation alone cannot say which "
            "of these drive M4: several move together because of the season and the product mix.", ""]

    # step 2: causal diagram
    rep += ["### Step 2. What physics says causes what", "",
            "```mermaid",
            "flowchart LR",
            "  SEA[Season and customer orders] --> MIX[Product mix<br/>glass/can vs PET]",
            "  SEA --> WX[Outdoor temperature, sun]",
            "  MIX --> PH[Plate cooler heat]",
            "  MIX --> SH[Cold store product heat]",
            "  VOL[Litres] --> PH",
            "  VOL --> SH",
            "  WX --> GAIN[Heat gains: store walls, tank, pipes]",
            "  PH --> Q[Cooling load on the glycol]",
            "  SH --> Q",
            "  GAIN --> Q",
            "  Q --> M4[Chiller electricity M4]",
            "  WX --> COP[Chiller efficiency COP]",
            "  SET[Glycol setpoint, 20 Jul] --> COP",
            "  SET --> GS[Glycol supply °C]",
            "  VALVE[Bypass valve repair, 20 Jul] --> COP",
            "  COP --> M4",
            "  Q --> GR[Glycol return °C]",
            "  SH --> CS[Cold store air °C]",
            "```", "",
            "Reading the diagram:",
            "- **Glycol return temperature is an effect of the load, not a cause of M4.** Using it as an input "
            "(as the pilot does) lets the model \"explain\" M4 with a symptom of the same load. The pilot's value is also "
            "taken 15 minutes in the future; past values are known in time, but are still a symptom of the load.",
            "- **Season is a confounder for the 20 Jul change.** It moves the mix and the weather at the same time as "
            "the change. A before/after comparison that ignores it credits the change with what the season did.",
            "- **Litres alone are the wrong measure of work.** A litre of glass or can needs about four times the cooling "
            "of a litre of PET.", ""]

    # step 3: tests
    rep += ["### Step 3. Testing the diagram against the data", ""]
    # T1 litres vs heat, and the per-litre ratio
    pre = d[(~d.fault_week) & (d.index < CHANGE.normalize()) & d.production_day]
    b, se, r2, n = ols(pre.m4_kwh, pre[["outdoor_c", "coldfill_l", "pet_l"]])
    ratio_data = b.coldfill_l / b.pet_l
    # delta-method standard error of the ratio (ignoring the covariance term: rough)
    ratio_se = abs(ratio_data) * np.sqrt((se.coldfill_l / b.coldfill_l) ** 2 + (se.pet_l / b.pet_l) ** 2)
    # glass/can per litre: plate cooler + cold-store heat averaged over the glass/can litres (500 ml can has none)
    per_l_cold = CP_DRINK * (T_IN - T_OUT_COLD) + pre.store_heat_kwh.sum() * 3600 / pre.coldfill_l.sum()
    per_l_pet = CP_DRINK * (T_IN - T_OUT_PET)
    t1 = pd.DataFrame({"term": b.index, "coefficient": b.values, "std error": se.values})
    rep += ["**T1. Does a glass/can litre cost more cooling than a PET litre, as physics says?** "
            f"Daily M4 on production days before 20 Jul (n = {n}, R² = {r2:.2f}):", "",
            md_table(t1, floatfmt="{:.4f}"), "",
            f"- Data: one glass/can litre costs {ratio_data:.1f} ± {2 * ratio_se:.1f} times the M4 of a PET litre (± 2 s.e.).",
            f"- Physics: {per_l_cold:.0f} kJ/L for glass/can (plate + cold store, averaged over the glass/can mix in "
            f"this period) vs {per_l_pet:.0f} kJ/L for PET "
            f"= {per_l_cold / per_l_pet:.1f} times.",
            f"- r(M4, litres packed) = {dd.m4_kwh.corr(dd.litres_total):.2f} vs r(M4, physics heat) = "
            f"{dd.m4_kwh.corr(dd.heat_kwh):.2f}, daily.", ""]

    # T2 glycol return is a mediator
    hp = h[(~h.fault_week) & (h.index < CHANGE)].copy()
    b1, se1, r21, n1 = ols(hp.m4_kw, hp[["outdoor_temp_c", "heat_kwh"]])
    b2, se2, r22, n2 = ols(hp.m4_kw, hp[["outdoor_temp_c", "heat_kwh", "glycol_return_c"]])
    t2 = pd.DataFrame({"model": ["M4 ~ outdoor + heat", "M4 ~ outdoor + heat + glycol return"],
                       "heat coef (kW per kWh)": [b1.heat_kwh, b2.heat_kwh],
                       "outdoor coef (kW/°C)": [b1.outdoor_temp_c, b2.outdoor_temp_c],
                       "glycol return coef (kW/°C)": [np.nan, b2.glycol_return_c], "R²": [r21, r22], "n hours": [n1, n2]})
    rep += ["**T2. Is glycol return a cause or an effect?** Hourly, before 20 Jul:", "",
            md_table(t2, floatfmt="{:.3f}"), "",
            f"- r(glycol return, production heat) = {hp.glycol_return_c.corr(hp.heat_kwh):.2f}, hourly: the return "
            "temperature follows the load.",
            f"- Adding glycol return moves the heat coefficient from {b1.heat_kwh:.3f} to {b2.heat_kwh:.3f}: it takes "
            "credit for the load. Its coefficient describes the load, not an effect of the glycol temperature.", ""]

    # T3 cold store warms when glass/can are packed
    cs = h[(~h.fault_week) & (~h.sunday)]
    day = (cs.index.hour >= 6) & (cs.index.hour < 22)
    cs = cs[day]
    bins = pd.cut(cs.store_heat_kwh, [-0.1, 0.1, 100, 200, 400, 1000], labels=["0", "0-100", "100-200", "200-400", ">400"])
    t3 = cs.groupby(bins, observed=True).agg(hours=("cold_store_c", "size"), cold_store_mean_c=("cold_store_c", "mean"),
                                              share_above_4c=("cold_store_c", lambda v: 100 * (v > 4).mean()),
                                              outdoor_mean_c=("outdoor_temp_c", "mean"))
    rep += ["**T3. Does packing glass and can warm the cold store?** Mon–Sat, 06–22, by product heat entering the "
            "store in that hour (kWh):", "", md_table(t3, index=True, floatfmt="{:.1f}"), "",
            "If outdoor temperature were the cause, the outdoor column would rise with the store temperature. There is no "
            "dose-response above zero: hours with more product heat are not warmer than hours with a little. The clear "
            "step is between no glass/can and some.", ""]
    mid = h[(~h.fault_week) & (~h.sunday) & (h.index.hour >= 12) & (h.index.hour < 16)]
    t3b = mid.groupby(np.where(mid.store_heat_kwh > 0, "glass/can packed", "none packed")).agg(
        hours=("cold_store_c", "size"), cold_store_mean_c=("cold_store_c", "mean"),
        share_above_4c=("cold_store_c", lambda v: 100 * (v > 4).mean()), outdoor_mean_c=("outdoor_temp_c", "mean"))
    rep += ["Same check inside one time window (Mon–Sat 12:00–16:00), so the time of day cannot explain it:", "",
            md_table(t3b, index=True, floatfmt="{:.1f}"), ""]

    # T4 20 Jul: naive vs like-for-like
    win_pre = d[(d.index >= "2026-06-01") & (d.index < CHANGE.normalize()) & d.production_day & ~d.sunday]
    win_post = d[(d.index > CHANGE.normalize()) & (d.index < "2026-09-01") & d.production_day & ~d.sunday]
    naive = 100 * (1 - win_post.m4_kwh.mean() / win_pre.m4_kwh.mean())
    both = pd.concat([win_pre.assign(when="before"), win_post.assign(when="after")])
    both["heat_bin"] = pd.qcut(both.heat_kwh, 4, labels=["Q1 low", "Q2", "Q3", "Q4 high"])
    t4 = both.pivot_table(index="heat_bin", columns="when", values=["m4_kwh", "outdoor_c"], aggfunc="mean", observed=True)
    t4.columns = [f"{a} {b}" for a, b in t4.columns]
    cnt = both.pivot_table(index="heat_bin", columns="when", values="m4_kwh", aggfunc="size", observed=True)
    t4["days before"], t4["days after"] = cnt["before"], cnt["after"]
    t4["M4 change %"] = 100 * (t4["m4_kwh after"] / t4["m4_kwh before"] - 1)
    w = t4[["days before", "days after"]].min(axis=1)
    like = float((t4["M4 change %"] * w).sum() / w.sum())
    t4 = t4[["days before", "days after", "m4_kwh before", "m4_kwh after", "M4 change %", "outdoor_c before", "outdoor_c after"]]
    heat_drop = 100 * (1 - win_post.heat_kwh.mean() / win_pre.heat_kwh.mean())
    edges = pd.qcut(both.heat_kwh, 4, retbins=True)[1]

    def like_for_like(df: pd.DataFrame) -> float:
        b = pd.cut(df.heat_kwh, edges, include_lowest=True)
        g = df.groupby([b, "when"], observed=True).m4_kwh.agg(["mean", "size"]).unstack("when")
        g = g.dropna()
        chg = 100 * (g[("mean", "after")] / g[("mean", "before")] - 1)
        wt = g[[("size", "before"), ("size", "after")]].min(axis=1)
        return float((chg * wt).sum() / wt.sum())

    rng = np.random.default_rng(42)
    boots = []
    for _ in range(2000):
        bb = pd.concat([win_pre.sample(len(win_pre), replace=True, random_state=rng).assign(when="before"),
                        win_post.sample(len(win_post), replace=True, random_state=rng).assign(when="after")])
        boots.append(like_for_like(bb))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    bb, sb, _, nb = ols(both.m4_kwh, both[["heat_kwh"]].assign(after=(both.when == "after").astype(float)))
    reg_pct = 100 * bb.after / win_pre.m4_kwh.mean()
    reg_lo, reg_hi = 100 * (bb.after - 1.96 * sb.after) / win_pre.m4_kwh.mean(), \
        100 * (bb.after + 1.96 * sb.after) / win_pre.m4_kwh.mean()
    q1 = both[both.heat_bin == "Q1 low"].groupby("when").heat_kwh.mean()
    rep += ["**T4. The 20 Jul change: naive vs like-for-like.** Production days Mon–Sat, 1 Jun–19 Jul vs 21 Jul–31 Aug:", "",
            f"- Naive: M4 fell {naive:.1f} % per day. Over the same windows the physics heat from production fell {heat_drop:.1f} %.",
            f"- Like-for-like (same production-heat quarter, weighted by days): M4 changed {like:+.1f} %; 95 % range "
            f"{lo:+.1f} to {hi:+.1f} % (2,000 bootstrap resamples of days).",
            f"- Regression, daily M4 on production heat plus an after-20-Jul term (n = {nb}): {reg_pct:+.1f} %, "
            f"95 % range {reg_lo:+.1f} to {reg_hi:+.1f} %.", "",
            md_table(t4, index=True, floatfmt="{:.1f}"), "",
            ("**Both ranges include zero: with production heat alone, this first look cannot tell the change from no "
             "change.** " if lo < 0 < hi and reg_lo < 0 < reg_hi else "")
            + f"The quarters disagree in sign, and Q1 is unbalanced (mean heat {q1.get('before', np.nan):.0f} kWh/day "
            f"before vs {q1.get('after', np.nan):.0f} after). Outdoor °C before is missing on days in the stuck window. "
            "This is a first look, not the answer: Deep water will model weather and load together.", ""]

    # step 4
    rep += ["### Step 4. What this means for the next stages", "",
            "| Variable | Role | Use it? |", "|---|---|---|",
            "| Production heat (plate + store), from batch log and plan | Cause (load) | Yes, the main input |",
            "| Outdoor temperature, solar | Cause (COP, heat gains) | Yes; forecasts for prediction; not in the stuck window |",
            "| Glycol supply setpoint | Cause (COP), set by people | Yes, as a known setting |",
            "| Glycol return temperature, ΔT | Effect of the load | No as a model input; yes as a physics check of the load |",
            "| Cold store air °C | Effect of product heat and gains | Only as a limit, not as an input |",
            "| Litres packed (total) | Proxy for load, blind to mix | Only split by format, or as heat |",
            "| Date / season | Confounder (mix, weather) | Control for it through the causes, not as a trend term |", ""]
    return rep


def main() -> None:
    loop, site, fill, batch = load_raw()
    h, d = prepare(loop, site, fill, batch)
    rep = ["# Shore, step 2: data profile",
           "",
           "Generated by `work/shore-profile.py` from `data/` (read only). Every number and table here comes from that "
           "script. Findings, not changes: the cleaning decisions go in `shore-data-log.md`.", "",
           "Contents: 1. Data structure · 2. Key findings, with evidence · 3. From correlation to causality · "
           "Appendix A1–A8: detailed checks.", ""]
    rep += overview_section(loop, site, fill, batch)
    rep += findings_section(loop, site, fill, batch, h, d)
    rep += causality_section(h, d)
    rep += ["---", "", "# Appendix: detailed checks", ""]
    rep += detail_sections(loop.copy(), site.copy(), fill.copy(), batch.copy())
    OUT.write_text("\n".join(rep) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()

