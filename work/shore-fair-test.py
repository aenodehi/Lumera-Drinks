"""Shore, steps 4-5: reproduce the pilot's numbers, then test its model fairly.

Run from the repo root (after `make shore-clean`):  python3 work/shore-fair-test.py
Writes work/shore-fair-test.md and work/shore-fair-test-results.csv.

Design: two splits × three input sets, all with the pilot's model form (linear regression).
  Splits:  random 80/20 inside 1 Dec 2025 - 30 Apr 2026 (the pilot's)  |  by date: train on that period,
           test on 1 May - 20 Jul 05:45, the weeks before the change, which the model has never seen.
  Inputs:  as given      outdoor °C² (raw), litres packed in the hour, glycol return 15 min LATER (shift -1)
           hour-ahead    outdoor °C² of the previous hour, litres planned for the hour (A13),
                         mean glycol return of the previous hour  -> all known when the hour starts
           day-ahead     outdoor °C² of the hour as forecast (actual used as a perfect forecast, A14),
                         litres planned for the hour, no glycol term -> what a planner has the day before
The by-date test excludes the stuck outdoor-sensor hours for every input set, so all rows compare like with like.
"""
from __future__ import annotations

import importlib.util
import io
import os
import contextlib
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import train_test_split

ROOT = Path(__file__).resolve().parents[1]
WORK, DATA = ROOT / "work", ROOT / "data"
TRAIN = ("2025-12-01", "2026-05-01")          # plant time, [start, end): the pilot's training months
TEST = ("2026-05-01", "2026-07-20 06:00")     # before the setpoint and valve change
REPORT = {"r2": 0.934, "rmse": 12.3, "mean_kw": 65.0, "cv_rmse": 19.0, "glycol_coef": 24.5963,
          "n_train": 11575, "n_test": 2894}    # cooling-model-accuracy-report.pdf


def reproduce_pilot() -> dict:
    """Run the pilot's own script, unchanged, on data/ and capture its --json output."""
    spec = importlib.util.spec_from_file_location("pilot", DATA / "assistant-pilot" / "cooling_model.py")
    mod = importlib.util.module_from_spec(spec)
    buf = io.StringIO()
    import sys
    argv = sys.argv
    sys.argv = ["cooling_model.py", str(DATA), "--json"]
    dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True          # never write __pycache__ into data/
    try:
        with contextlib.redirect_stdout(buf):
            spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
        sys.dont_write_bytecode = dont_write
    import json
    out = buf.getvalue().strip().splitlines()
    return {"text": "\n".join(out[:-1]), **json.loads(out[-1])}


def build_frame() -> pd.DataFrame:
    q = pd.read_csv(WORK / "shore-clean-15min.csv", parse_dates=["t", "plant_time"])
    h = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t", "plant_time"])
    fmt = ["glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l"]
    h["litres"] = h[fmt].sum(axis=1)
    h["outdoor_prev_c"] = h.outdoor_temp_c.shift(1)             # previous hour, cleaned
    h["glycol_return_prev_c"] = h.glycol_return_c.shift(1)      # previous hour's mean
    h["litres_prev"] = h.litres.shift(1)                        # previous hour's actual litres (truly known)
    h["m4_prev_kw"] = h.m4_kw.shift(1)                          # persistence: last hour's mean M4
    q["hour"] = q.t.dt.floor("h")
    df = q.merge(h[["t", "litres", "litres_prev", "m4_prev_kw", "outdoor_raw_c", "outdoor_temp_c", "outdoor_prev_c",
                    "glycol_return_prev_c", "stuck_outdoor", "fit_ok"]].rename(columns={"t": "hour"}),
                 on="hour", how="left")
    df["glycol_return_next_c"] = df.glycol_return_c.shift(-1)    # the pilot's "aligned" return: 15 min later
    df["f_given_temp_sq"] = df.outdoor_raw_c ** 2
    df["f_ahead_temp_sq"] = df.outdoor_prev_c ** 2
    df["f_day_temp_sq"] = df.outdoor_temp_c ** 2
    return df


INPUTS = {
    "as given": ["f_given_temp_sq", "litres", "glycol_return_next_c"],
    "hour-ahead": ["f_ahead_temp_sq", "litres", "glycol_return_prev_c"],
    "hour-ahead, previous-hour litres": ["f_ahead_temp_sq", "litres_prev", "glycol_return_prev_c"],
    "day-ahead": ["f_day_temp_sq", "litres"],
}


def metrics(y: pd.Series, p: np.ndarray, hours: pd.Series) -> dict:
    err = p - y.to_numpy()
    hourly = pd.DataFrame({"y": y.to_numpy(), "p": p, "h": hours.to_numpy()}).groupby("h").mean()
    return {"rmse_kw": float(np.sqrt((err ** 2).mean())),
            "bias_pct": float(100 * err.mean() / y.mean()),
            "cv_rmse_pct": float(100 * np.sqrt((err ** 2).mean()) / y.mean()),
            "rmse_hourly_kw": float(np.sqrt(((hourly.p - hourly.y) ** 2).mean())),
            "r2": float(1 - (err ** 2).sum() / ((y - y.mean()) ** 2).sum()),
            "mean_kw": float(y.mean())}


def run(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows, monthly = [], []
    in_train = (df.plant_time >= TRAIN[0]) & (df.plant_time < TRAIN[1])
    in_test = (df.plant_time >= TEST[0]) & (df.plant_time < TEST[1]) & ~df.stuck_outdoor
    for name, cols in INPUTS.items():
        d = df.dropna(subset=cols + ["chillers_kw"])
        tr_all = d[in_train.loc[d.index]]
        # random split, as the pilot did
        Xa, Xb, ya, yb, ha, hb = train_test_split(tr_all[cols], tr_all.chillers_kw, tr_all.hour,
                                                  test_size=0.2, random_state=42)
        m = LinearRegression().fit(Xa, ya)
        rows.append({"inputs": name, "split": "random 80/20 (pilot)", "train": "random 80 % of 1 Dec-30 Apr",
                     "test": "random 20 % of 1 Dec-30 Apr", "n_train": len(Xa), "n_test": len(Xb),
                     **metrics(yb, m.predict(Xb), hb), "glycol_coef": m.coef_[2] if len(cols) == 3 else np.nan})
        # by date: train on all of Dec-Apr, test on the unseen weeks before the change
        te = d[in_test.loc[d.index]]
        m = LinearRegression().fit(tr_all[cols], tr_all.chillers_kw)
        p = m.predict(te[cols])
        rows.append({"inputs": name, "split": "by date", "train": "1 Dec 2025-30 Apr 2026",
                     "test": "1 May-20 Jul 05:45 (stuck sensor hours out)", "n_train": len(tr_all), "n_test": len(te),
                     **metrics(te.chillers_kw, p, te.hour), "glycol_coef": m.coef_[2] if len(cols) == 3 else np.nan,
                     "train_last": tr_all.plant_time.max(), "test_first": te.plant_time.min(),
                     "test_last": te.plant_time.max()})
        te = te.assign(p=p, month=te.plant_time.dt.to_period("M"))
        for mo, g in te.groupby("month"):
            mm = metrics(g.chillers_kw, g.p.to_numpy(), g.hour)
            monthly.append({"inputs": name, "month": str(mo), "n": len(g), "rmse_kw": mm["rmse_kw"],
                            "bias_pct": mm["bias_pct"], "mean_kw": mm["mean_kw"]})
    # persistence: no model, predict each reading with last hour's mean M4 (known at the start of the hour)
    d = df.dropna(subset=["m4_prev_kw", "chillers_kw"])
    te = d[in_test.loc[d.index]]
    rows.append({"inputs": "persistence (no model)", "split": "by date", "train": "none",
                 "test": "1 May-20 Jul 05:45 (stuck sensor hours out)", "n_train": 0, "n_test": len(te),
                 **metrics(te.chillers_kw, te.m4_prev_kw.to_numpy(), te.hour), "glycol_coef": np.nan,
                 "train_last": pd.NaT, "test_first": te.plant_time.min(), "test_last": te.plant_time.max()})
    return pd.DataFrame(rows), pd.DataFrame(monthly)


FOLDS = [("Feb", "2026-02-01", "2026-03-01"), ("Mar", "2026-03-01", "2026-04-01"),
         ("Apr", "2026-04-01", "2026-05-01"), ("May", "2026-05-01", "2026-06-01"),
         ("Jun-20 Jul", "2026-06-01", "2026-07-20 06:00")]   # June and the few unstuck July hours together


def rolling_origin(df: pd.DataFrame) -> pd.DataFrame:
    """Rolling-origin test before the change: for each month, train on every earlier month from 1 Dec, test on that
    month. Stuck outdoor-sensor hours are left out of every test month."""
    rows = []
    for label, a, b in FOLDS:
        tr_mask = (df.plant_time >= TRAIN[0]) & (df.plant_time < a)
        te_mask = (df.plant_time >= a) & (df.plant_time < b) & ~df.stuck_outdoor
        for name in ["as given", "hour-ahead"]:
            cols = INPUTS[name]
            d = df.dropna(subset=cols + ["chillers_kw"])
            tr, te = d[tr_mask.loc[d.index]], d[te_mask.loc[d.index]]
            m = LinearRegression().fit(tr[cols], tr.chillers_kw)
            rows.append({"test month": label, "inputs": name, "train": f"1 Dec-{pd.Timestamp(a) - pd.Timedelta('1D'):%d %b}",
                         "n_train": len(tr), "n_test": len(te), **metrics(te.chillers_kw, m.predict(te[cols]), te.hour),
                         "test_first": te.plant_time.min(), "test_last": te.plant_time.max(),
                         "train_last": tr.plant_time.max()})
        d = df.dropna(subset=["m4_prev_kw", "chillers_kw"])
        te = d[te_mask.loc[d.index]]
        rows.append({"test month": label, "inputs": "persistence (no model)", "train": "none", "n_train": 0,
                     "n_test": len(te), **metrics(te.chillers_kw, te.m4_prev_kw.to_numpy(), te.hour),
                     "test_first": te.plant_time.min(), "test_last": te.plant_time.max(), "train_last": pd.NaT})
    return pd.DataFrame(rows)


def setpoint_diagnostic(df: pd.DataFrame) -> dict:
    """The pilot's saving check, redone with the glycol return taken back down by the setpoint change.
    Diagnostic only: shows how much of the 30 % comes from the glycol input moving with the setpoint."""
    cols = INPUTS["as given"]
    d = df.dropna(subset=cols + ["chillers_kw"])
    tr = d[(d.plant_time >= TRAIN[0]) & (d.plant_time < TRAIN[1])]
    Xa, _, ya, _ = train_test_split(tr[cols], tr.chillers_kw, test_size=0.2, random_state=42)
    m = LinearRegression().fit(Xa, ya)
    chk = d[(d.plant_time >= "2026-08-10") & (d.plant_time < "2026-09-21")]
    pre = d[(d.plant_time >= "2026-07-06") & (d.plant_time < "2026-07-20 06:00")]
    post = d[(d.plant_time >= "2026-07-20 06:00") & (d.plant_time < "2026-08-03")]
    exp = m.predict(chk[cols]).sum() * 0.25 / 1000
    act = chk.chillers_kw.sum() * 0.25 / 1000
    shifted = chk[cols].assign(glycol_return_next_c=chk.glycol_return_next_c - 1.0)
    exp_shift = m.predict(shifted).sum() * 0.25 / 1000
    hh = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t", "plant_time"])
    hh["plate_heat_kwh"] = (hh.cooling_cold_l * 30 + hh.cooling_pet_l * 14) * 4.0 / 3600   # A4, A5
    hh["coldfill_l"] = hh[["glass_330ml_l", "can_330ml_l", "can_500ml_l"]].sum(axis=1)
    hh["dt_k"] = hh.glycol_return_c - hh.glycol_supply_c

    def win(a, b):
        return hh[(hh.plant_time >= a) & (hh.plant_time < b)]
    hpre, hpost = win("2026-07-06", "2026-07-20 06:00"), win("2026-07-20 06:00", "2026-08-03")
    htr, hchk = win(*TRAIN), win("2026-08-10", "2026-09-21")

    def idle(x):
        return x[(x.cooling_cold_l + x.cooling_pet_l) == 0]
    a15 = {"sup_train": htr.glycol_supply_c.mean(), "sup_chk": hchk.glycol_supply_c.mean(),
           "dt_idle_train": idle(htr).dt_k.mean(), "dt_idle_chk": idle(hchk).dt_k.mean(),
           "n_idle_train": len(idle(htr)), "n_idle_chk": len(idle(hchk))}
    return {**a15, "plate_pre": hpre.plate_heat_kwh.mean(), "plate_post": hpost.plate_heat_kwh.mean(),
            "cf_pre": hpre.coldfill_l.sum() / 1000, "cf_post": hpost.coldfill_l.sum() / 1000,
            "coef": m.coef_[2], "expected": exp, "actual": act, "saving": 100 * (1 - act / exp),
            "expected_shift": exp_shift, "saving_shift": 100 * (1 - act / exp_shift),
            "ret_pre": pre.glycol_return_c.mean(), "ret_post": post.glycol_return_c.mean(),
            "sup_pre": pre.glycol_supply_c.mean(), "sup_post": post.glycol_supply_c.mean(),
            "kw_pre": pre.chillers_kw.mean(), "kw_post": post.chillers_kw.mean()}


def fmt_table(df: pd.DataFrame, cols: list[str], f: dict) -> str:
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df[cols].itertuples(index=False):
        lines.append("| " + " | ".join((f.get(c, "{}").format(v) if not (isinstance(v, float) and np.isnan(v)) else "–")
                                       for c, v in zip(cols, r)) + " |")
    return "\n".join(lines)


def main() -> None:
    pilot = reproduce_pilot()
    df = build_frame()
    res, monthly = run(df)
    sd = setpoint_diagnostic(df)
    ro = rolling_origin(df)
    ro.to_csv(WORK / "shore-fair-test-rolling.csv", index=False, float_format="%.4f")
    res.to_csv(WORK / "shore-fair-test-results.csv", index=False, float_format="%.4f")

    def pick(inputs, split):
        return res[(res.inputs == inputs) & (res.split.str.startswith(split))].iloc[0]
    given_rand, given_date = pick("as given", "random"), pick("as given", "by date")
    ahead_date, day_date = pick("hour-ahead", "by date"), pick("day-ahead", "by date")
    prevl_date = pick("hour-ahead, previous-hour litres", "by date")
    persist = pick("persistence (no model)", "by date")

    rep = ["# Shore: a fair test of the pilot's cooling model", "",
           "Generated by `work/shore-fair-test.py` from the clean tables (`make all`). Every number below comes from "
           "that script.", "",
           "## 1. The pilot's numbers reproduce", "",
           "The pilot's script, run unchanged on `data/`:", "", "```", pilot["text"], "```", "",
           "| | report | rerun |", "|---|---|---|",
           f"| training / test readings | {REPORT['n_train']} / {REPORT['n_test']} | {pilot['n_train']} / {pilot['n_test']} |",
           f"| R² | {REPORT['r2']} | {pilot['r2']} |",
           f"| RMSE, kW | {REPORT['rmse']} | {pilot['rmse']} |",
           f"| CV(RMSE), % | {REPORT['cv_rmse']} | {pilot['cv_rmse']} |",
           f"| glycol return coefficient, kW/°C | {REPORT['glycol_coef']} | {pilot['coef'][2]} |",
           f"| saving 10 Aug-20 Sep | 30.4 % | {pilot['saving']} % |", "",
           "## 2. Why the report's test is not fair", "",
           "The plant would use the model to predict each hour before it happens. The report's test breaks that in "
           "two ways:", "",
           "1. **Random split.** Test readings sit between training readings 15 minutes apart, on the same days. "
           "The model is tested on days it has already seen, so the error looks smaller than it will be on a new day.",
           "2. **An input from the future.** `glycol_return_aligned = glycol_return.shift(-1)` is the return "
           "temperature 15 minutes *after* the reading starts. Nobody knows it before the hour. It is also an effect of "
           "the cooling load, not a cause of M4 (profile, section 3, test T2), so it carries the answer into the inputs.",
           "", "Two smaller problems: the model was trained on winter and spring only, then used on August and "
           "September; and \"litres packed\" ignores the mix (a glass/can litre needs about four times the cooling of "
           "a PET litre).", "",
           "## 3. Test design", "",
           "| | train | test |", "|---|---|---|",
           f"| Random split (the pilot's) | random 80 % of {TRAIN[0]} to 30 Apr 2026 | the other 20 % of the same days |",
           f"| By date (fair) | all of {TRAIN[0]} to 30 Apr 2026 | 1 May to 20 Jul 2026 05:45 (before the change), "
           "stuck outdoor-sensor hours excluded |", "",
           "| Inputs | outdoor | production | glycol |", "|---|---|---|---|",
           "| as given (pilot) | outdoor °C², same hour, raw | litres packed in the hour | return 15 min later |",
           "| hour-ahead (fair) | outdoor °C², previous hour | litres planned for the hour (A13) | mean return of the previous hour |",
           "| day-ahead | outdoor °C², forecast for the hour (A14) | litres planned for the hour (A13) | none |", "",
           "Same model form as the pilot throughout (linear regression on 15-min readings), so the differences come "
           "from the test, not from a better model. Test period is before 20 Jul, so the change cannot affect it.", "",
           "## 4. Results beside the report", ""]
    show = res.copy()
    show = pd.concat([pd.DataFrame([{"inputs": "report", "split": "random 80/20 (pilot)", "train": "1 Dec-30 Apr",
                                     "test": "random 20 %", "n_train": REPORT["n_train"], "n_test": REPORT["n_test"],
                                     "rmse_kw": REPORT["rmse"], "bias_pct": np.nan, "cv_rmse_pct": REPORT["cv_rmse"],
                                     "rmse_hourly_kw": np.nan, "r2": REPORT["r2"], "mean_kw": REPORT["mean_kw"],
                                     "glycol_coef": REPORT["glycol_coef"]}]), show], ignore_index=True)
    rep += [fmt_table(show, ["inputs", "split", "train", "test", "n_train", "n_test", "rmse_kw", "bias_pct",
                             "cv_rmse_pct", "rmse_hourly_kw", "r2", "glycol_coef"],
                      {"rmse_kw": "{:.1f}", "bias_pct": "{:+.1f}", "cv_rmse_pct": "{:.1f}", "rmse_hourly_kw": "{:.1f}",
                       "r2": "{:.3f}", "glycol_coef": "{:.2f}", "n_train": "{:,}", "n_test": "{:,}"}), "",
            "RMSE in kW on 15-min readings; `rmse_hourly_kw` on hourly means. Bias = mean(prediction − meter) ÷ "
            "mean(meter). Glycol coefficient in kW per °C of return temperature.", "",
            "By-date test, month by month:", "",
            fmt_table(monthly, ["inputs", "month", "n", "mean_kw", "rmse_kw", "bias_pct"],
                      {"mean_kw": "{:.1f}", "rmse_kw": "{:.1f}", "bias_pct": "{:+.1f}"}), "",
            "July holds only 19 Jul 13:00-20 Jul 05:45 (the rest of July is in the stuck-sensor window): 16 hours, "
            "mostly a Sunday night, so its per-cent bias sits on a small mean. Read May and June.", "",
            "## 5. Why the numbers differ", "",
            f"- **Split alone** (inputs as given): RMSE {given_rand.rmse_kw:.1f} → {given_date.rmse_kw:.1f} kW, "
            f"bias {given_rand.bias_pct:+.1f} → {given_date.bias_pct:+.1f} %. A small change, because the future glycol "
            "return carries the answer: it rises with the load in any month, so the model looks good even on weeks it "
            "has not seen.",
            f"- **Fair inputs as well** (hour-ahead, by date): RMSE {ahead_date.rmse_kw:.1f} kW "
            f"({ahead_date.rmse_kw / REPORT['rmse']:.1f} times the report's), bias {ahead_date.bias_pct:+.1f} %, "
            f"CV(RMSE) {ahead_date.cv_rmse_pct:.1f} %, above the 30 % limit the report itself quotes. Without the future "
            "return, the model must predict the load from the weather and total litres, and total litres are blind to "
            "the mix.",
            f"- **A naive forecast** (\"same as last hour\", no model at all): RMSE {persist.rmse_kw:.1f} kW, bias "
            f"{persist.bias_pct:+.1f} %. The fair version of the pilot's model beats it by only "
            f"{persist.rmse_kw - ahead_date.rmse_kw:.1f} kW: its inputs add little beyond what last hour already shows.",
            f"- **Previous hour's actual litres** instead of the plan (truly known in time): RMSE "
            f"{prevl_date.rmse_kw:.1f} kW, bias {prevl_date.bias_pct:+.1f} %, close to the planned-litres version "
            f"({ahead_date.rmse_kw:.1f} kW). Whether the plan is exact is not what limits this model.",
            f"- **Day-ahead** (what Open sea needs): RMSE {day_date.rmse_kw:.1f} kW, bias {day_date.bias_pct:+.1f} %.",
            f"- **The glycol coefficient** is {given_rand.glycol_coef:.1f} kW/°C as given and "
            f"{ahead_date.glycol_coef:.1f} kW/°C with the previous hour's return. It measures how much the return "
            "temperature tracks the load, not what a warmer glycol does to the chillers. The datasheet's sensitivity "
            "(about 3 % less power per °C) is for the *leaving* (supply) glycol, a setting; this coefficient is on the "
            "*return*, a symptom of the load. The two cannot be compared, and a positive return coefficient says nothing "
            "about the setpoint.", "",
            "## 6. What this means for the saving claim", "",
            "The setpoint change moved the model's own input. Two weeks either side of 20 Jul 06:00:", "",
            "| | 6-20 Jul | 20 Jul-3 Aug | change |", "|---|---|---|---|",
            f"| glycol supply, °C | {sd['sup_pre']:.2f} | {sd['sup_post']:.2f} | {sd['sup_post'] - sd['sup_pre']:+.2f} |",
            f"| glycol return, °C | {sd['ret_pre']:.2f} | {sd['ret_post']:.2f} | {sd['ret_post'] - sd['ret_pre']:+.2f} |",
            f"| M4, kW | {sd['kw_pre']:.1f} | {sd['kw_post']:.1f} | {sd['kw_post'] - sd['kw_pre']:+.1f} |",
            f"| plate-cooler heat, kWh per hour (physics) | {sd['plate_pre']:.1f} | {sd['plate_post']:.1f} | "
            f"{sd['plate_post'] - sd['plate_pre']:+.1f} |",
            f"| glass/can litres packed, thousand | {sd['cf_pre']:.0f} | {sd['cf_post']:.0f} | "
            f"{sd['cf_post'] - sd['cf_pre']:+.0f} |", "",
            f"With a coefficient of {sd['coef']:+.1f} kW per °C of return temperature, a return that is about 1 °C "
            f"warmer makes the model expect about {sd['coef']:.0f} kW more, every 15 minutes, even if the load is the "
            "same: it reads the warmer return as extra load. Whatever the meter does, that extra expectation is "
            "counted as \"saving\". (M4 itself rose after 20 Jul: the weeks after carried more production load, as the "
            "table shows, and were hot, while the outdoor sensor was stuck in the weeks before. So that rise says nothing "
            "about the change on its own.)", "",
            "| saving check, 10 Aug-20 Sep | expected MWh | metered MWh | saving |", "|---|---|---|---|",
            f"| pilot, as given | {sd['expected']:.1f} | {sd['actual']:.1f} | {sd['saving']:.1f} % |",
            f"| same model, return taken back down 1.0 °C | {sd['expected_shift']:.1f} | {sd['actual']:.1f} | "
            f"{sd['saving_shift']:.1f} % |", "",
            "Taking the return back down by exactly 1.0 °C rests on assumption **A15**: at the same load, the return "
            "temperature moves with the supply setpoint (return − supply unchanged). Evidence, with the plate cooler idle:", "",
            "| | training months (Dec-Apr) | saving check (10 Aug-20 Sep) |", "|---|---|---|",
            f"| glycol supply, °C | {sd['sup_train']:.2f} | {sd['sup_chk']:.2f} |",
            f"| return − supply with the plate cooler idle, K | {sd['dt_idle_train']:.2f} (n = {sd['n_idle_train']} h) | "
            f"{sd['dt_idle_chk']:.2f} (n = {sd['n_idle_chk']} h) |", "",
            f"The supply moved {sd['sup_chk'] - sd['sup_train']:+.2f} °C; the idle ΔT moved only "
            f"{sd['dt_idle_chk'] - sd['dt_idle_train']:+.2f} K (warmer weather adds idle load in August). So the 1.0 °C "
            "shift is a fair first approximation, not an exact one.", "",
            f"About {sd['saving'] - sd['saving_shift']:.0f} of the {sd['saving']:.0f} percentage points come from the "
            "setpoint raising the model's input, not from the meter. The rest is still not a clean saving: the August "
            "mix had far less glass and can (profile K2), and this winter-trained model has never seen August. "
            "This is a diagnostic of the pilot's number, not our answer: Deep water measures the saving properly.", "",
            "## 7. Rolling-origin test: more than one test window", "",
            "One test window is thin evidence. Here each month before the change is tested in turn, with the model "
            "trained on every earlier month from 1 Dec (an expanding window). The months after 20 Jul are left out on "
            "purpose: there, a gap between model and meter mixes the model's error with the effect of the change.", "",
            fmt_table(ro.assign(cv=ro.cv_rmse_pct).pivot_table(index="test month", columns="inputs", values="rmse_kw",
                                                               sort=False).reset_index(),
                      ["test month", "as given", "hour-ahead", "persistence (no model)"],
                      {"as given": "{:.1f}", "hour-ahead": "{:.1f}", "persistence (no model)": "{:.1f}"}), "",
            "RMSE in kW. Bias and CV(RMSE) of the fair (hour-ahead) model by month:", "",
            fmt_table(ro[ro.inputs == "hour-ahead"],
                      ["test month", "train", "n_train", "n_test", "mean_kw", "rmse_kw", "bias_pct", "cv_rmse_pct"],
                      {"n_train": "{:,}", "n_test": "{:,}", "mean_kw": "{:.1f}", "rmse_kw": "{:.1f}",
                       "bias_pct": "{:+.1f}", "cv_rmse_pct": "{:.1f}"}), "",
            (lambda h, p: f"- The fair model's CV(RMSE) is above 30 % in {int((h.cv_rmse_pct > 30).sum())} of "
             f"{len(h)} months (range {h.cv_rmse_pct.min():.0f}-{h.cv_rmse_pct.max():.0f} %). It beats the naive "
             f"forecast in {int((h.rmse_kw.values < p.rmse_kw.values).sum())} of {len(h)} months, never by much "
             f"(at most {(p.rmse_kw.values - h.rmse_kw.values).max():.1f} kW).")(
                ro[ro.inputs == "hour-ahead"].reset_index(drop=True),
                ro[ro.inputs == "persistence (no model)"].reset_index(drop=True)),
            "- The single by-date window (sections 3-5) is not an unlucky choice: every month tells the same story. "
            "With fair inputs this model form cannot predict the chiller meter well; Shallows replaces it with a "
            "physics model.", "",
            "## 8. Assumptions added", "",
            "- **A13**: the hourly litres packed equal the plan known before the hour. Using the previous hour's actual "
            "litres instead gives a similar error (section 5), so this assumption does not flatter the result much.",
            "- **A15**: at equal load, the glycol return moves with the supply setpoint (section 6).",
            "- **A14**: the day-ahead test uses the measured outdoor temperature as a perfect forecast. A real "
            "forecast adds error, so the day-ahead error is also slightly optimistic.", ""]
    (WORK / "shore-fair-test.md").write_text("\n".join(rep) + "\n", encoding="utf-8")
    print("wrote work/shore-fair-test.md, work/shore-fair-test-results.csv")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
