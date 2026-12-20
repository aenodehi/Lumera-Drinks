"""Shore, step 3: clean the raw data. Reads data/ (never edits it), writes:

  work/shore-clean-15min.csv     chiller meter and glycol, 15 min, with a continuous time column and flags
  work/shore-clean-hourly.csv    one row per hour: M4, site, weather, filling, plate-cooler litres, flags
  work/shore-clean-batches.csv   batch log with continuous times, running minutes and flags
  work/shore-data-log.md         every change: dates, rows affected, reason (generated from this script)

Run from the repo root:  python3 work/shore-clean.py

Time: the plant clock jumps on the DST days. Every table gets `t` (continuous time, plant winter time,
no jumps or repeats) for joins and models, and keeps `plant_time` for reports. Assumption IDs (A..) refer to
work/assumptions.md.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
WORK = ROOT / "work"

DST_START = pd.Timestamp("2026-03-29 03:00")          # first summer-time reading (02:00-02:59 skipped)
DST_END = pd.Timestamp("2026-10-25 02:00")            # 02:00-02:59 occurs twice; the first is summer time
STUCK = (pd.Timestamp("2026-06-29 03:00"), pd.Timestamp("2026-07-19 13:00"))   # plant time, inclusive
FAULT_WEEK = (pd.Timestamp("2026-11-09"), pd.Timestamp("2026-11-16"))          # plant dates [start, end)
CHANGE = pd.Timestamp("2026-07-20 06:00")             # setpoint and bypass valve change, plant time
UNSEEN_DAY = pd.Timestamp("2026-08-27")
COLD_FORMATS = ("330 ml glass", "330 ml can", "500 ml can")   # cooled to 2 °C; PET to 18 °C (A5)

LOG: list[dict] = []


def log(change: str, rows: int, period: str, reason: str, file: str) -> None:
    LOG.append({"#": len(LOG) + 1, "file": file, "change": change, "period": period, "rows": rows, "reason": reason})


def to_continuous(plant: pd.Series) -> pd.Series:
    """Plant clock -> continuous winter time. Summer time (DST_START <= t, until the first pass through
    DST_END hour) is shifted back one hour. Rows must be in file order so the repeated hour can be told apart."""
    plant = plant.reset_index(drop=True)
    summer = (plant >= DST_START) & (plant < DST_END)
    rep = (plant >= DST_END) & (plant < DST_END + pd.Timedelta("1h"))
    # first pass through the repeated hour is still summer time
    first_pass = rep & ~plant.where(rep).duplicated(keep="first")
    summer |= first_pass
    return plant - pd.to_timedelta(summer.astype(int), unit="h")


def to_continuous_unambiguous(plant: pd.Series) -> pd.Series:
    """For times that never fall in the repeated hour (the batch log). Raises if one does."""
    amb = (plant >= DST_END) & (plant < DST_END + pd.Timedelta("1h"))
    if amb.any():
        raise ValueError(f"{int(amb.sum())} batch times fall in the repeated DST hour; cannot place them")
    summer = (plant >= DST_START) & (plant < DST_END)
    return plant - pd.to_timedelta(summer.astype(int), unit="h")


def clean_loop() -> pd.DataFrame:
    raw = pd.read_csv(DATA / "bms-cooling-loop-15min.csv", parse_dates=["timestamp"])
    df = raw.rename(columns={"timestamp": "plant_time"})
    df["t"] = to_continuous(df.plant_time)
    assert df.t.is_unique and df.t.is_monotonic_increasing
    n_dup = int(df.plant_time.duplicated(keep=False).sum())
    log("Added continuous time `t` (summer time shifted back 1 h); kept `plant_time`.", len(df),
        "29 Mar 03:00 - 25 Oct 02:59 (first pass)", "The plant clock skips an hour in March and repeats one in October; "
        f"{n_dup} rows share a plant time on 25 Oct. Joins and models need one time per reading.",
        "bms-cooling-loop-15min.csv")
    df["fault_week"] = (df.plant_time >= FAULT_WEEK[0]) & (df.plant_time < FAULT_WEEK[1])
    log("Flagged `fault_week` (kept, to be excluded from fitting).", int(df.fault_week.sum()), "9-15 Nov 2026",
        "Chiller fault (README). Glycol supply rose to about 0 °C (profile K5): the plant did not run as normal.",
        "bms-cooling-loop-15min.csv")
    full = pd.date_range(df.t.min(), df.t.max(), freq="15min")
    missing = full.difference(pd.DatetimeIndex(df.t))
    # the unseen day is 26 Aug 23:00 - 27 Aug 22:45 in continuous (winter) time
    unseen = (missing >= UNSEEN_DAY - pd.Timedelta("1h")) & (missing < UNSEEN_DAY + pd.Timedelta("23h"))
    gap = missing[~unseen]
    log("Left the 15-min readings missing (no values filled).", len(gap), f"{gap.min()} - {gap.max()} (continuous time)",
        "BMS gap, cause unknown. M4 is the quantity to predict; filling it would invent the answer. Hours with fewer "
        "than four readings get no hourly M4.", "bms-cooling-loop-15min.csv")
    return df[["t", "plant_time", "chillers_kw", "glycol_supply_c", "glycol_return_c", "fault_week"]]


def clean_hourly_source(name: str) -> pd.DataFrame:
    raw = pd.read_csv(DATA / name, parse_dates=["timestamp"])
    df = raw.rename(columns={"timestamp": "plant_time"})
    df["t"] = to_continuous(df.plant_time)
    assert df.t.is_unique and df.t.is_monotonic_increasing
    log("Added continuous time `t`; kept `plant_time`.", len(df), "29 Mar 03:00 - 25 Oct 02:59 (first pass)",
        "Same clock rule as the 15-min file, so all files join on `t`.", name)
    return df


def plate_cooler_litres(batch: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Litres on the plate cooler in each hour, split by target temperature, spread evenly over the running
    minutes of each batch (A3)."""
    out = pd.DataFrame(0.0, index=index, columns=["cooling_cold_l", "cooling_pet_l"])
    for r in batch.itertuples():
        segs = [(r.cool_start_t, r.cool_end_t)]
        if pd.notna(r.stopped_t):
            segs = [(r.cool_start_t, r.stopped_t), (r.restarted_t, r.cool_end_t)]
        mins = pd.DatetimeIndex(np.concatenate(
            [pd.date_range(a, b, freq="1min", inclusive="left").values for a, b in segs]))
        if len(mins) == 0:
            continue
        col = "cooling_cold_l" if r.pack_format in COLD_FORMATS else "cooling_pet_l"
        per_h = pd.Series(r.litres / len(mins), index=mins).resample("1h").sum()
        out[col] = out[col].add(per_h, fill_value=0)
    return out.reindex(index).fillna(0.0)


def clean_batches() -> pd.DataFrame:
    b = pd.read_csv(DATA / "batch-log.csv",
                    parse_dates=["cool_start", "cooler_stopped_from", "cooler_restarted", "cool_end"])
    b["cool_start_t"] = to_continuous_unambiguous(b.cool_start)
    b["cool_end_t"] = to_continuous_unambiguous(b.cool_end)
    b["stopped_t"] = to_continuous_unambiguous(b.cooler_stopped_from)
    b["restarted_t"] = to_continuous_unambiguous(b.cooler_restarted)
    stop_min = ((b.restarted_t - b.stopped_t).dt.total_seconds() / 60).fillna(0)
    b["run_min"] = (b.cool_end_t - b.cool_start_t).dt.total_seconds() / 60 - stop_min
    b["target_c"] = np.where(b.pack_format.isin(COLD_FORMATS), 2.0, 18.0)
    log("Added continuous times and `run_min` (cooling minutes without the night/weekend stop), `target_c`.",
        len(b), "whole year", "Needed to place each batch's cooling in the right hours. No batch time falls in the "
        "repeated DST hour (checked).", "batch-log.csv")
    h = b.cool_start.dt.hour
    b["outside_staffing"] = (h < 6) | (h >= 22)
    log("Flagged `outside_staffing` (kept).", int(b.outside_staffing.sum()), "whole year",
        "Cooling starts before 06:00 or after 22:00, when the plate cooler is said to be unstaffed. Real records; "
        "relevant to the Open sea limits, not an error to remove.", "batch-log.csv")
    return b


def rebuild_outdoor(h: pd.DataFrame) -> tuple[pd.Series, pd.DataFrame]:
    """Sensitivity check only (A8): rebuild outdoor °C in the stuck window from relative humidity, solar and
    the time of day, never from M4 or any plant load. Validated on held-out weeks first."""
    m = h.copy()
    hr = m.plant_time.dt.hour
    X = pd.DataFrame({"log_rh": np.log(m.outdoor_rh_pct), "solar": m.solar_w_m2,
                      "sin_h": np.sin(2 * np.pi * hr / 24), "cos_h": np.cos(2 * np.pi * hr / 24),
                      "day": (m.t - m.t.min()).dt.total_seconds() / 86400}, index=m.index)
    X["log_rh_x_cos"] = X.log_rh * X.cos_h
    y = m.outdoor_temp_c
    near = (m.plant_time >= STUCK[0] - pd.Timedelta("35D")) & (m.plant_time <= STUCK[1] + pd.Timedelta("35D"))
    ok = near & y.notna() & X.notna().all(axis=1)
    folds = {"held out 1-21 Jun": ("2026-06-01", "2026-06-22"),
             "held out 20 Jul-9 Aug": ("2026-07-20", "2026-08-10")}
    rows = []
    for name, (a, b) in folds.items():
        test = ok & (m.plant_time >= a) & (m.plant_time < b)
        train = ok & ~test
        mdl = LinearRegression().fit(X[train], y[train])
        err = mdl.predict(X[test]) - y[test]
        rows.append({"fold": name, "train hours": int(train.sum()), "test hours": int(test.sum()),
                     "RMSE °C": float(np.sqrt((err ** 2).mean())), "bias °C": float(err.mean()),
                     "daily-mean RMSE °C": float(np.sqrt((err.groupby(m.plant_time[test].dt.date).mean() ** 2).mean()))})
    mdl = LinearRegression().fit(X[ok], y[ok])
    stuck = m.stuck_outdoor & X.notna().all(axis=1)
    rebuilt = pd.Series(np.nan, index=m.index)
    rebuilt[stuck] = mdl.predict(X[stuck])
    return rebuilt, pd.DataFrame(rows)


BATCH_COLS = ["batch", "product", "pack_format", "litres", "target_c", "cool_start_t", "stopped_t", "restarted_t",
              "cool_end_t", "run_min", "outside_staffing", "cool_start", "cooler_stopped_from", "cooler_restarted",
              "cool_end"]

# column -> (unit, description) for work/shore-clean-structure.md
DESCR = {
    "t": ("time", "Continuous time (plant winter time, no jumps or repeats). Join key for all clean tables."),
    "plant_time": ("time", "Plant clock as in the raw file (jumps on the DST days). For reports."),
    "chillers_kw": ("kW", "M4: both chillers (compressors + condenser fans), average over the 15 min from `t`."),
    "m4_kw": ("kW = kWh/h", "Hourly mean of the four 15-min M4 readings; missing if any reading is missing."),
    "m4_readings": ("count", "Number of 15-min M4 readings in the hour (4 = complete)."),
    "glycol_supply_c": ("°C", "Glycol leaving the chillers (spot reading; hourly mean in the hourly table)."),
    "glycol_return_c": ("°C", "Glycol back to the chillers. An effect of the load: not a model input."),
    "site_elec_kwh": ("kWh", "Main site electricity meter, energy in the hour."),
    "outdoor_temp_c": ("°C", "Roof weather station, hourly mean. Missing in the stuck window (cleaned)."),
    "outdoor_raw_c": ("°C", "Outdoor temperature as received (includes the stuck 16.5 °C readings)."),
    "outdoor_rebuilt_c": ("°C", "Rebuilt outdoor temperature, stuck window only. Sensitivity checks only."),
    "outdoor_rh_pct": ("%", "Outdoor relative humidity, hourly mean."),
    "solar_w_m2": ("W/m²", "Solar radiation, hourly mean."),
    "cold_store_c": ("°C", "Cold store air, hourly mean. A quality limit, not a model input."),
    "glass_330ml_l": ("L", "Litres packed in the hour, line A, 330 ml glass."),
    "can_330ml_l": ("L", "Litres packed in the hour, line A, 330 ml can."),
    "can_500ml_l": ("L", "Litres packed in the hour, line A, 500 ml can."),
    "pet_1l_l": ("L", "Litres packed in the hour, line B, 1 l PET."),
    "pet_1_5l_l": ("L", "Litres packed in the hour, line B, 1.5 l PET."),
    "cooling_cold_l": ("L", "Litres on the plate cooler in the hour, cooled to 2 °C (glass/can products)."),
    "cooling_pet_l": ("L", "Litres on the plate cooler in the hour, cooled to 18 °C (PET products)."),
    "unseen_day": ("flag", "Thu 27 Aug 2026 (withheld; no data)."),
    "stuck_outdoor": ("flag", "Outdoor sensor stuck (29 Jun 03:00 - 19 Jul 13:00 plant time)."),
    "sunday": ("flag", "Sunday (plant closed; chillers still run)."),
    "fault_week": ("flag", "Chiller fault week, 9-15 Nov 2026."),
    "after_change": ("flag", "On or after the setpoint and valve change, 20 Jul 2026 06:00."),
    "fit_ok": ("flag", "Hour a model may learn from: M4 present, not fault week, not the unseen day."),
    "batch": ("id", "Batch number."), "product": ("code", "Product code."),
    "pack_format": ("text", "Pack format (5 values)."), "litres": ("L", "Litres of finished drink."),
    "target_c": ("°C", "Plate cooler outlet: 2 °C (glass/can) or 18 °C (PET)."),
    "cool_start_t": ("time", "Cooling start, continuous time."), "cool_end_t": ("time", "Cooling end, continuous time."),
    "stopped_t": ("time", "Cooler stopped mid-batch (night/weekend), continuous time."),
    "restarted_t": ("time", "Cooler restarted, continuous time."),
    "run_min": ("min", "Cooling minutes, stop period excluded."),
    "outside_staffing": ("flag", "Cooling started before 06:00 or after 22:00."),
    "cool_start": ("time", "Cooling start, plant clock."), "cool_end": ("time", "Cooling end, plant clock."),
    "cooler_stopped_from": ("time", "Stop, plant clock."), "cooler_restarted": ("time", "Restart, plant clock."),
}


def write_structure(loop: pd.DataFrame, h: pd.DataFrame, batch: pd.DataFrame) -> None:
    """work/shore-clean-structure.md: what each clean table holds, column by column."""
    def table(df: pd.DataFrame) -> list[str]:
        out = ["| column | type | unit | missing % | min | max | description |", "|---|---|---|---|---|---|---|"]
        for c in df.columns:
            s = df[c]
            kind = ("flag" if s.dtype == bool else "time" if pd.api.types.is_datetime64_any_dtype(s)
                    else "number" if pd.api.types.is_numeric_dtype(s) else "text")
            if kind == "flag":
                lo, hi = "", f"{int(s.sum())} true"
            elif kind == "number":
                lo, hi = f"{s.min():.4g}", f"{s.max():.4g}"
            elif kind == "time":
                lo, hi = str(s.min())[:16], str(s.max())[:16]
            else:
                lo, hi = "", f"{s.nunique()} distinct"
            unit, d = DESCR.get(c, ("", ""))
            out.append(f"| `{c}` | {kind} | {unit} | {100 * s.isna().mean():.1f} | {lo} | {hi} | {d} |")
        return out

    flags = ["unseen_day", "stuck_outdoor", "sunday", "fault_week", "after_change", "fit_ok"]
    lines = ["# Shore: structure of the clean data", "",
             "Generated by `work/shore-clean.py`. Raw structure: section 1 of `shore-profile.md`. "
             "Changes from raw to clean: `shore-data-log.md`.", "",
             "## Tables", "",
             "| file | grain | rows | key | period (continuous time) |", "|---|---|---|---|---|",
             f"| `shore-clean-15min.csv` | 15 min | {len(loop)} | `t` | {loop.t.min()} - {loop.t.max()} |",
             f"| `shore-clean-hourly.csv` | 1 h, every hour | {len(h)} | `t` | {h.t.min()} - {h.t.max()} |",
             f"| `shore-clean-batches.csv` | 1 row per batch | {len(batch)} | `batch` | "
             f"{batch.cool_start_t.min()} - {batch.cool_end_t.max()} |", "",
             "## How they fit together", "",
             "```mermaid",
             "flowchart LR",
             "  R1[raw bms-cooling-loop 15 min] -->|t added, flags| C15[shore-clean-15min]",
             "  C15 -->|mean of 4 readings per hour| CH[shore-clean-hourly<br/>one row per hour, key t]",
             "  R2[raw bms-site hourly] -->|t added; stuck outdoor set missing| CH",
             "  R3[raw filling hourly] -->|t added| CH",
             "  R4[raw batch-log] -->|continuous times, run_min| CB[shore-clean-batches]",
             "  CB -->|litres spread over running minutes| CH",
             "  CH --> F{{flags: fit_ok, after_change,<br/>stuck_outdoor, fault_week, sunday, unseen_day}}",
             "```", "",
             "Use `fit_ok` to choose training hours, `after_change` to split before/after 20 Jul, and `t` for every "
             "join. The plant clock (`plant_time`) is for reports only.", "",
             "## Flags in the hourly table", "",
             "| flag | hours true | share % |", "|---|---|---|"]
    lines += [f"| `{f}` | {int(h[f].sum())} | {100 * h[f].mean():.1f} |" for f in flags]
    lines += ["", "## `shore-clean-hourly.csv`", ""] + table(h)
    lines += ["", "## `shore-clean-15min.csv`", ""] + table(loop)
    lines += ["", "## `shore-clean-batches.csv`", ""] + table(batch) + [""]
    (WORK / "shore-clean-structure.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    loop = clean_loop()
    site = clean_hourly_source("bms-site-hourly.csv")
    fill = clean_hourly_source("filling-hourly-by-format.csv")
    batch = clean_batches()

    # hourly M4 from complete hours only
    g = loop.set_index("t").resample("1h")
    m4 = pd.DataFrame({"m4_kw": g.chillers_kw.mean(), "m4_readings": g.chillers_kw.count(),
                       "glycol_supply_c": g.glycol_supply_c.mean(), "glycol_return_c": g.glycol_return_c.mean()})
    unseen_h = (m4.index >= UNSEEN_DAY - pd.Timedelta("1h")) & (m4.index < UNSEEN_DAY + pd.Timedelta("23h"))
    no_m4 = (m4.m4_readings < 4) & ~unseen_h
    m4.loc[m4.m4_readings < 4, ["m4_kw", "glycol_supply_c", "glycol_return_c"]] = np.nan
    log("Hourly M4 = mean of the four 15-min readings; set missing if any reading is missing.", int(no_m4.sum()),
        "11 Feb 2026 09:00-14:59 (continuous time)", "An hour with 1-3 readings is not an hourly average. "
        "M4 in kW averaged over an hour equals kWh in that hour.", "shore-clean-hourly.csv")

    idx = pd.date_range(min(site.t.min(), m4.index.min()), max(site.t.max(), m4.index.max()), freq="1h")
    h = pd.DataFrame(index=idx)
    h.index.name = "t"
    h = h.join(m4).join(site.set_index("t").drop(columns="plant_time")).join(
        fill.set_index("t").drop(columns="plant_time"))
    plant = site.set_index("t").plant_time.reindex(idx)
    # hours missing from every source (the unseen day): plant time from the clock rule
    summer = (idx >= DST_START - pd.Timedelta("1h")) & (idx < DST_END - pd.Timedelta("1h"))
    h.insert(0, "plant_time", plant.fillna(pd.Series(idx + pd.to_timedelta(summer.astype(int), unit="h"), index=idx)))
    h = h.reset_index()

    h["unseen_day"] = h.plant_time.dt.normalize() == UNSEEN_DAY
    h["stuck_outdoor"] = (h.plant_time >= STUCK[0]) & (h.plant_time <= STUCK[1])
    h["outdoor_raw_c"] = h.outdoor_temp_c
    h.loc[h.stuck_outdoor, "outdoor_temp_c"] = np.nan
    log("Set `outdoor_temp_c` to missing; raw value kept in `outdoor_raw_c`.", int(h.stuck_outdoor.sum()),
        "29 Jun 03:00 - 19 Jul 13:00 (plant time)", "The sensor read exactly 16.5 °C for 491 hours, day and night, "
        "while RH and solar kept moving (profile K1). Main analysis: missing (A8).", "shore-clean-hourly.csv")
    rebuilt, val = rebuild_outdoor(h)
    h["outdoor_rebuilt_c"] = rebuilt
    log("Added `outdoor_rebuilt_c` for the stuck window only, from RH, solar and time of day (not from M4).",
        int(rebuilt.notna().sum()), "29 Jun 03:00 - 19 Jul 13:00", "Sensitivity check only: rerun later results "
        "with it and see if conclusions change. Validation errors are in the data log.", "shore-clean-hourly.csv")

    pc = plate_cooler_litres(batch, pd.DatetimeIndex(h.t))
    h["cooling_cold_l"], h["cooling_pet_l"] = pc.cooling_cold_l.values, pc.cooling_pet_l.values
    assert abs(pc.values.sum() - batch.litres.sum()) < 1, "plate-cooler litres must add up to the batch log"
    log("Added plate-cooler litres per hour, split by target (2 °C: glass/can; 18 °C: PET).", len(batch),
        "whole year", "The batch log has intervals, not hours. Litres are spread evenly over each batch's running "
        "minutes (A3); totals match the batch log.", "shore-clean-hourly.csv")

    h["sunday"] = h.plant_time.dt.dayofweek == 6
    h["fault_week"] = (h.plant_time >= FAULT_WEEK[0]) & (h.plant_time < FAULT_WEEK[1])
    h["after_change"] = h.plant_time >= CHANGE
    h["fit_ok"] = h.m4_kw.notna() & ~h.fault_week & ~h.unseen_day
    log("Added flags `sunday`, `after_change` (from 20 Jul 06:00), `fit_ok` (M4 present, not fault week, "
        "not the unseen day).", len(h), "whole year", "One place to decide which hours a model may learn from. "
        "Sundays are kept: the chillers still run for the cold store.", "shore-clean-hourly.csv")

    # write outputs
    loop.to_csv(WORK / "shore-clean-15min.csv", index=False, float_format="%.10g")
    h.to_csv(WORK / "shore-clean-hourly.csv", index=False, float_format="%.10g")
    batch = batch[BATCH_COLS]
    batch.to_csv(WORK / "shore-clean-batches.csv", index=False)
    write_structure(loop, h, batch)

    lg = pd.DataFrame(LOG)
    lines = ["# Shore: data log", "",
             "Generated by `work/shore-clean.py`. The raw files in `data/` are never edited; every change below is "
             "made in code. Rows = rows affected. Assumption IDs refer to `work/assumptions.md`.", "",
             "| " + " | ".join(lg.columns) + " |", "|" + "---|" * len(lg.columns)]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in lg.itertuples(index=False)]
    lines += ["", "## Not changed, on purpose", "",
              "- **M4 values**: none removed or capped. The rolling-median spike test flags normal batch-driven steps "
              "(profile A3), so it is not a reason to delete data.",
              "- **Cold store above 4 °C** (1,902 hours): real readings, kept. A limit question for Open sea, not a "
              "data error.",
              "- **Sundays**: kept, flagged.",
              "- **Mixed formats in one hour on one line** (10 hours): changeovers, kept.", "",
              "## Rebuilt outdoor temperature: validation on held-out weeks", "",
              "Linear model of outdoor °C on log RH, solar, hour of day (sin, cos), day number, log RH × cos(hour); "
              "trained on 35 days either side of the stuck window. Each fold hides three weeks and predicts them.", "",
              "| " + " | ".join(val.columns) + " |", "|" + "---|" * len(val.columns)]
    lines += ["| " + " | ".join(f"{v:.2f}" if isinstance(v, float) else str(v) for v in r) + " |"
              for r in val.itertuples(index=False)]
    worst = val.loc[val["RMSE °C"].idxmax()]
    lines += ["", f"The rebuild is rough: in the hot fold ({worst.fold}) it is off by {worst['bias °C']:+.1f} °C on "
              f"average (RMSE {worst['RMSE °C']:.1f} °C). It misses heat waves, so it will read too cool in hot spells.",
              "", "Use: a check only. If a later result changes when the rebuilt values replace the missing ones, "
              "the result depends on the stuck window and must say so.", "",
              "## Output files", "",
              f"- `work/shore-clean-15min.csv`: {len(loop)} rows",
              f"- `work/shore-clean-hourly.csv`: {len(h)} rows (one per continuous hour, incl. the empty unseen day)",
              f"- `work/shore-clean-batches.csv`: {len(batch)} rows",
              "- Column-by-column description: `work/shore-clean-structure.md`", ""]
    (WORK / "shore-data-log.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote work/shore-clean-15min.csv, -hourly.csv, -batches.csv, shore-clean-structure.md, shore-data-log.md")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
