"""Shallows, step 3: the M4 physics model, as pre-registered in work/shallows-step3-plan.md (commit ed30563).

Run from the repo root (after `make shallows-energy`):  python3 work/shallows-m4-model.py
Writes work/shallows-m4-results.json (every number and verdict) and work/shallows-m4-model.md (rendered only from it).

Layers: thermal load Q (kW of cooling) -> efficiency COP -> electricity M4 = Q / COP (kW electric).
  Q    = Q_known + UA · max(0, T_surr − T_store) + B0          (Q_known fixed from step 1, not refitted)
  COP  = η · T_evap / (T_cond − T_evap),  T_evap = T_set − ΔT_e,  T_cond = T_out + ΔT_c   (kelvin)
T_set is the glycol supply SETPOINT (known before each hour), not the measured supply (A40).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
spec = importlib.util.spec_from_file_location("physics", WORK / "shallows-physics.py")
ph = importlib.util.module_from_spec(spec)
sys.modules["physics"] = ph
spec.loader.exec_module(ph)

PLAN_COMMIT = "ed30563"
CHANGE = pd.Timestamp("2026-07-20 06:00")
K0 = 273.15
DTE, DTC = 5.0, 10.0                                   # A38 main approaches
BOUNDS = {"eta": (0.15, 0.80), "ua": (0.0, 5.0), "b0": (0.0, 150.0)}
STARTS = [(e, u, b) for e in (0.25, 0.45, 0.65) for u in (0.5, 2.0, 4.0) for b in (10.0, 60.0, 120.0)]
N_BOOT = 500
SEED = 20261222
MIN_FOLD_HOURS = 50
IDENT_HALF_WIDTH, IDENT_CORR, IDENT_SHIFT = 0.15, 0.9, 0.15
PASS_CV, PASS_NMBE, PASS_PERSIST_FOLDS = 30.0, 10.0, 4
COP_RANGE = (1.5, 8.0)
SENS_RANGE = (1.5, 6.0)                                # %/K implied glycol sensitivity, flagged outside
SELECT_IMPROVE = 0.05
RESULTS = WORK / "shallows-m4-results.json"


# ---------------------------------------------------------------------------------------------------------------
# Physics
# ---------------------------------------------------------------------------------------------------------------
def cop_carnot(eta, t_set_c, t_out_c, dte=DTE, dtc=DTC):
    """Carnot-fraction COP; temperatures in °C in, kelvin inside."""
    te = np.asarray(t_set_c, float) - dte + K0
    tc = np.asarray(t_out_c, float) + dtc + K0
    return eta * te / (tc - te)


def cop_datasheet(c0, c1, t_set_c, t_out_c, t_ref_c):
    """Datasheet-shaped COP: +3 % per °C warmer setpoint (ratings), linear fall with outdoor air above 15 °C."""
    pct = ph.ratings().glycol_pct_per_k_colder / 100
    return c0 * (1 + pct * (np.asarray(t_set_c, float) - t_ref_c)) * (1 - c1 * (np.asarray(t_out_c, float) - 15))


def setpoint_c(plant_time: pd.Series) -> np.ndarray:
    """A40: −2.0 °C before 20 Jul 06:00, −1.0 °C after (setpoint from the ratings sheet, +1 K per the README)."""
    before = ph.ratings().setpoint_before_c
    return np.where(plant_time.to_numpy() >= np.datetime64(CHANGE), before + 1.0, before)


class Spec:
    """One model specification. `fit` returns the parameter vector; `predict` gives M4 (kW electric)."""

    def __init__(self, name="main", surround="outdoor", store="delayed", plate="0 h", dte=DTE, dtc=DTC,
                 cop="carnot", ops=False, qscale=1.0, sscale=1.0, split_eta=False):
        self.name, self.surround, self.store, self.plate = name, surround, store, plate
        self.dte, self.dtc, self.cop, self.ops = dte, dtc, cop, ops
        self.qscale, self.sscale, self.split_eta = qscale, sscale, split_eta

    # parameter layout
    def names(self):
        eff = (["c0", "c1"] if self.cop == "datasheet" else (["eta_pre", "eta_post"] if self.split_eta else ["eta"]))
        return eff + ["ua", "b0"] + (["b1"] if self.ops else [])

    def bounds(self):
        lo, hi = [], []
        for n in self.names():
            b = {"c0": (0.5, 10.0), "c1": (0.0, 0.05), "eta_pre": BOUNDS["eta"], "eta_post": BOUNDS["eta"],
                 "b1": (0.0, 100.0)}.get(n, BOUNDS.get(n))
            lo.append(b[0]); hi.append(b[1])
        return np.array(lo), np.array(hi)

    def starts(self):
        if self.cop == "datasheet":
            return [(c0, c1, u, b) + ((30.0,) if self.ops else ()) for c0 in (2.0, 4.0) for c1 in (0.005, 0.02)
                    for u in (0.5, 2.0) for b in (20.0, 80.0)]
        out = []
        for e, u, b in STARTS:
            s = (e, e) if self.split_eta else (e,)
            out.append(s + (u, b) + ((30.0,) if self.ops else ()))
        return out

    # inputs
    def load_parts(self, X: dict) -> tuple[np.ndarray, np.ndarray]:
        store = X["store_delayed"] if self.store == "delayed" else X["store_same"]
        plate = X["plate_0"] if self.plate == "0 h" else X["plate_05"]
        qk = self.qscale * (plate + self.sscale * store + X["tank"])
        surr = X["t_out"] if self.surround == "outdoor" else np.full_like(X["t_out"], 20.0)
        return qk, np.maximum(0.0, surr - ph.ratings().store_setpoint_c)

    def thermal(self, p, X):
        d = dict(zip(self.names(), p))
        qk, env = self.load_parts(X)
        q = qk + d["ua"] * env + d["b0"]
        if self.ops:
            q = q + d["b1"] * X["staffed"]
        return q

    def cop_of(self, p, X):
        d = dict(zip(self.names(), p))
        if self.cop == "datasheet":
            return cop_datasheet(d["c0"], d["c1"], X["t_set"], X["t_out"], ph.ratings().setpoint_before_c)
        eta = np.where(X["after"], d["eta_post"], d["eta_pre"]) if self.split_eta else d["eta"]
        return cop_carnot(eta, X["t_set"], X["t_out"], self.dte, self.dtc)

    def predict(self, p, X):
        return self.thermal(p, X) / self.cop_of(p, X)

    def fit(self, X, y, starts=None):
        lo, hi = self.bounds()
        best = None
        for s in (starts or self.starts()):
            s = np.clip(np.array(s, float), lo + 1e-9, hi - 1e-9)
            r = least_squares(lambda p: self.predict(p, X) - y, s, bounds=(lo, hi), method="trf", x_scale="jac")
            if best is None or r.cost < best.cost:
                best = r
        return best.x


# ---------------------------------------------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------------------------------------------
def load() -> pd.DataFrame:
    th = pd.read_csv(WORK / "shallows-thermal-hourly.csv", parse_dates=["t", "plant_time"])
    cl = pd.read_csv(WORK / "shore-clean-hourly.csv", parse_dates=["t"])
    fmt = ["glass_330ml_l", "can_330ml_l", "can_500ml_l", "pet_1l_l", "pet_1_5l_l"]
    cl["litres"] = cl[fmt].fillna(0).sum(axis=1)
    h = th.merge(cl[["t", "litres"]], on="t", how="left")
    h["plate_kw_05"] = ph.spread(h.plate_kw.to_numpy(), ph.exp_kernel(96, 0.5))
    hr, dow = h.plant_time.dt.hour, h.plant_time.dt.dayofweek
    h["staffed"] = (((dow <= 4) & (hr >= 6) & (hr < 22)) | ((dow == 5) & (hr >= 6) & (hr < 14))).astype(float)
    h["t_set"] = setpoint_c(h.plant_time)
    h["m4_prev"] = h.m4_kw.shift(1)
    h["out_prev"] = h.outdoor_temp_c.shift(1)
    h["ret_prev"] = h.glycol_return_c.shift(1)
    h["month"] = h.plant_time.dt.to_period("M").astype(str)
    h["day"] = h.plant_time.dt.normalize()
    return h


def inputs(h: pd.DataFrame) -> dict:
    return {"plate_0": h.plate_kw.to_numpy(), "plate_05": h.plate_kw_05.to_numpy(),
            "store_delayed": h.store_product_kw.to_numpy(), "store_same": h.store_product_same_hour_kw.to_numpy(),
            "tank": h.tank_gain_kw.fillna(0).to_numpy(), "t_out": h.outdoor_temp_c.to_numpy(),
            "t_set": h.t_set.to_numpy(), "staffed": h.staffed.to_numpy(), "after": (h.plant_time >= CHANGE).to_numpy()}


def sub(X: dict, mask: np.ndarray) -> dict:
    return {k: v[mask] for k, v in X.items()}


# ---------------------------------------------------------------------------------------------------------------
# Metrics and validation
# ---------------------------------------------------------------------------------------------------------------
def metrics(y: np.ndarray, p: np.ndarray, day: np.ndarray) -> dict:
    e = p - y
    rmse = float(np.sqrt((e ** 2).mean()))
    dd = pd.DataFrame({"y": y, "p": p, "d": day}).groupby("d").sum()
    de = dd.p - dd.y
    return {"n": int(len(y)), "rmse_kw": rmse, "mae_kw": float(np.abs(e).mean()), "nmbe_pct": float(100 * e.mean() / y.mean()),
            "cv_rmse_pct": float(100 * rmse / y.mean()), "daily_cv_pct": float(100 * np.sqrt((de ** 2).mean()) / dd.y.mean()),
            "daily_bias_pct": float(100 * de.mean() / dd.y.mean())}


def fair_pilot_X(h: pd.DataFrame) -> np.ndarray:
    """Shore's hour-ahead pilot (no future glycol), on hourly data: outdoor² of the previous hour, litres in the
    hour, glycol return of the previous hour."""
    return np.column_stack([np.ones(len(h)), h.out_prev.to_numpy() ** 2, h.litres.to_numpy(), h.ret_prev.to_numpy()])


def folds(h: pd.DataFrame, pre: np.ndarray, kind: str) -> list[tuple[str, np.ndarray, np.ndarray]]:
    months = sorted(set(h.month[pre]))
    out = []
    if kind == "lomo":
        for m in months:
            te = pre & (h.month == m).to_numpy()
            if te.sum() >= MIN_FOLD_HOURS:
                out.append((m, pre & ~(h.month == m).to_numpy(), te))
    else:   # rolling origin: Feb, Mar, Apr, May, Jun-20 Jul
        for label, a, b in [("Feb", "2026-02-01", "2026-03-01"), ("Mar", "2026-03-01", "2026-04-01"),
                            ("Apr", "2026-04-01", "2026-05-01"), ("May", "2026-05-01", "2026-06-01"),
                            ("Jun-20 Jul", "2026-06-01", str(CHANGE))]:
            t = h.plant_time
            out.append((label, pre & (t < a).to_numpy(), pre & ((t >= a) & (t < b)).to_numpy()))
    return out


def validate(h, X, y, pre, spec: Spec, kind: str, p_start=None, with_baselines=True) -> dict:
    """Fit on each fold's training hours only; score model, persistence and fair pilot on IDENTICAL held-out hours."""
    common = pre & np.isfinite(h.m4_prev.to_numpy()) & np.isfinite(fair_pilot_X(h)).all(axis=1)
    rows, pooled = [], {"model": [], "persistence": [], "fair pilot": [], "y": [], "day": []}
    Xp = fair_pilot_X(h)
    for label, tr, te in folds(h, common, kind):
        p = spec.fit(sub(X, tr), y[tr], starts=None if p_start is None else [p_start])
        pm = spec.predict(p, sub(X, te))
        row = {"fold": label, "train_hours": int(tr.sum()), "test_hours": int(te.sum()), "params": p.tolist(),
               "model": metrics(y[te], pm, h.day.to_numpy()[te])}
        pooled["model"].append(pm); pooled["y"].append(y[te]); pooled["day"].append(h.day.to_numpy()[te])
        if with_baselines:
            pp = h.m4_prev.to_numpy()[te]
            bp, *_ = np.linalg.lstsq(Xp[tr], y[tr], rcond=None)
            pf = Xp[te] @ bp
            row["persistence"] = metrics(y[te], pp, h.day.to_numpy()[te])
            row["fair pilot"] = metrics(y[te], pf, h.day.to_numpy()[te])
            pooled["persistence"].append(pp); pooled["fair pilot"].append(pf)
        rows.append(row)
    yy, dd = np.concatenate(pooled["y"]), np.concatenate(pooled["day"])
    out = {"folds": rows, "pooled": {k: metrics(yy, np.concatenate(v), dd) for k, v in pooled.items()
                                     if k not in ("y", "day") and v}}
    return out


def day_bootstrap(h, X, y, mask, spec: Spec, p0, n=N_BOOT, seed=SEED) -> np.ndarray:
    rng = np.random.default_rng(seed)
    days = h.day.to_numpy()[mask]
    idx_all = np.flatnonzero(mask)
    uniq = np.unique(days)
    pos = {d: idx_all[days == d] for d in uniq}
    out = []
    for _ in range(n):
        idx = np.concatenate([pos[d] for d in rng.choice(uniq, len(uniq), replace=True)])
        Xb = {k: v[idx] for k, v in X.items()}
        out.append(spec.fit(Xb, y[idx], starts=[p0]))
    return np.array(out)


# ---------------------------------------------------------------------------------------------------------------
def compute() -> dict:
    h = load()
    X = inputs(h)
    y = h.m4_kw.to_numpy()
    base = h.fit_ok.to_numpy() & np.isfinite(h.outdoor_temp_c.to_numpy()) & np.isfinite(y)
    pre = base & (h.plant_time < CHANGE).to_numpy()
    post = base & (h.plant_time >= CHANGE).to_numpy()
    main = Spec()
    names = main.names()
    lo, hi = main.bounds()

    # main fit, with all starts; do other starts reach a different optimum?
    fits = []
    for s in main.starts():
        r = least_squares(lambda p: main.predict(p, sub(X, pre)) - y[pre], np.clip(np.array(s), lo + 1e-9, hi - 1e-9),
                          bounds=(lo, hi), method="trf", x_scale="jac")
        fits.append((r.cost, r.x))
    fits.sort(key=lambda t: t[0])
    p_main = fits[0][1]
    alt = [f for f in fits if f[0] <= fits[0][0] * 1.001 and np.max(np.abs(f[1] - p_main) / np.maximum(np.abs(p_main), 1e-6)) > 0.05]
    on_bound = [n for n, v, a, b in zip(names, p_main, lo, hi) if min(v - a, b - v) <= 1e-3 * (b - a)]

    # identifiability
    boot = day_bootstrap(h, X, y, pre, main, p_main)
    corr = np.corrcoef(boot.T)
    ci = {n: (float(np.percentile(boot[:, i], 2.5)), float(np.percentile(boot[:, i], 97.5))) for i, n in enumerate(names)}
    shifts = {}
    for lab, sp in [("load × 0.9", Spec(qscale=0.9)), ("load × 1.1", Spec(qscale=1.1)),
                    ("cold-store × 0.74", Spec(sscale=0.74)), ("cold-store × 1.5", Spec(sscale=1.5))]:
        shifts[lab] = sp.fit(sub(X, pre), y[pre]).tolist()
    ident = {}
    for i, n in enumerate(names):
        v = p_main[i]
        half = (ci[n][1] - ci[n][0]) / 2
        others = [abs(corr[i, j]) for j in range(len(names)) if j != i]
        max_shift = max(abs(s[i] - v) for s in shifts.values()) / max(abs(v), 1e-9)
        checks = {"precision": bool(half <= IDENT_HALF_WIDTH * abs(v)), "separation": bool(max(others) < IDENT_CORR),
                  "stability": bool(max_shift <= IDENT_SHIFT)}
        ident[n] = {"value": float(v), "ci": ci[n], "half_width_rel": float(half / max(abs(v), 1e-9)),
                    "max_abs_corr": float(max(others)), "max_shift_rel": float(max_shift), "checks": checks,
                    "identified": all(checks.values())}

    # physics checks on the fitted hours
    Xpre = sub(X, pre)
    cop = main.cop_of(p_main, Xpre)
    q = main.thermal(p_main, Xpre)
    te = Xpre["t_set"] - DTE + K0
    tc = Xpre["t_out"] + DTC + K0
    sens = 100 * (1 / te + 1 / (tc - te))
    cap = ph.capacity_kw(np.minimum(Xpre["t_out"], 40))
    eer35 = float(cop_carnot(p_main[0], ph.ratings().setpoint_before_c, 35.0))

    # validation
    lomo = validate(h, X, y, pre, main, "lomo")
    roll = validate(h, X, y, pre, main, "rolling")
    fold_beats = sum(f["model"]["rmse_kw"] < f["persistence"]["rmse_kw"] for f in lomo["folds"])
    pm = lomo["pooled"]
    passes = {
        "cv_rmse": bool(pm["model"]["cv_rmse_pct"] <= PASS_CV),
        "nmbe": bool(abs(pm["model"]["nmbe_pct"]) <= PASS_NMBE),
        "beats_persistence_folds": bool(fold_beats >= PASS_PERSIST_FOLDS),
        "beats_fair_pilot_pooled": bool(pm["model"]["rmse_kw"] < pm["fair pilot"]["rmse_kw"]),
        "no_parameter_on_bound": bool(not on_bound),
        "cop_in_range": bool((cop >= COP_RANGE[0]).all() and (cop <= COP_RANGE[1]).all()),
    }

    # after 20 Jul: parameter shift, not a saving
    Xpost = sub(X, post)
    pred_post = main.predict(p_main, Xpost)
    p_post = main.fit(Xpost, y[post])
    after = {"hours": int(post.sum()), "nmbe_pct_with_pre_model": float(100 * (pred_post - y[post]).mean() / y[post].mean()),
             "cv_rmse_pct_with_pre_model": float(100 * np.sqrt(((pred_post - y[post]) ** 2).mean()) / y[post].mean()),
             "params_refit_post": dict(zip(names, map(float, p_post)))}

    # sensitivity runs
    variants = [Spec("cold-store surroundings 20 °C", surround="fixed20"), Spec("cold-store delay same hour", store="same"),
                Spec("plate delay 0.5 h", plate="0.5 h"), Spec("datasheet-shaped COP", cop="datasheet"),
                Spec("operations term (B1 × staffed)", ops=True), Spec("load × 0.9", qscale=0.9), Spec("load × 1.1", qscale=1.1),
                Spec("cold-store × 0.74", sscale=0.74), Spec("cold-store × 1.5", sscale=1.5)]
    variants += [Spec(f"approaches ΔTe {e:g}, ΔTc {c:g} K", dte=e, dtc=c) for e in (2, 5, 8) for c in (7, 10, 13)
                 if not (e == DTE and c == DTC)]
    sens_rows = []
    for v in variants:
        lv = validate(h, X, y, pre, v, "lomo", with_baselines=False)
        pv = v.fit(sub(X, pre), y[pre])
        sens_rows.append({"variant": v.name, "params": dict(zip(v.names(), map(float, pv))),
                          "cv_rmse_pct": lv["pooled"]["model"]["cv_rmse_pct"], "nmbe_pct": lv["pooled"]["model"]["nmbe_pct"]})
    split = Spec("separate η before / after 20 Jul (all-year fit)", split_eta=True)
    p_split = split.fit(sub(X, base), y[base])
    split_row = {"params": dict(zip(split.names(), map(float, p_split))),
                 "eta_ratio_post_to_pre": float(p_split[1] / p_split[0])}
    main_cv = pm["model"]["cv_rmse_pct"]
    better = [r["variant"] for r in sens_rows if r["cv_rmse_pct"] < (1 - SELECT_IMPROVE) * main_cv]

    # glycol ΔT check (descriptive, design-flow reference)
    q_all = main.thermal(p_main, sub(X, base))
    dfc = pd.DataFrame({"day": h.day.to_numpy()[base], "q": q_all, "dt": (h.glycol_return_c - h.glycol_supply_c).to_numpy()[base],
                        "after": X["after"][base]}).dropna()
    daily = dfc.groupby("day").agg(q=("q", "mean"), dt=("dt", "mean"), after=("after", "max"))
    daily["q_dt"] = daily.dt * ph.glycol_kw_per_k()
    gcheck = {}
    for lab, g in [("before", daily[~daily.after]), ("after", daily[daily.after])]:
        gcheck[lab] = {"days": int(len(g)), "ratio_model_to_dt_design": float(g.q.mean() / g.q_dt.mean()),
                       "corr": float(g[["q", "q_dt"]].corr().iloc[0, 1])}

    res = {
        "plan_commit": PLAN_COMMIT, "names": names, "params": dict(zip(names, map(float, p_main))),
        "bounds": dict(zip(names, zip(lo.tolist(), hi.tolist()))), "on_bound": on_bound,
        "n_fit_hours": int(pre.sum()), "n_starts": len(main.starts()), "alt_optima": len(alt),
        "identifiability": ident, "boot_corr": {f"{names[i]}~{names[j]}": float(corr[i, j])
                                                for i in range(len(names)) for j in range(i + 1, len(names))},
        "load_shift_fits": {k: dict(zip(names, v)) for k, v in shifts.items()},
        "physics": {"hours_cop_above_max": int((cop > COP_RANGE[1]).sum()), "hours_cop_below_min": int((cop < COP_RANGE[0]).sum()),
                    "cop_min": float(cop.min()), "cop_median": float(np.median(cop)), "cop_max": float(cop.max()),
                    "sens_pct_per_k_mean": float(sens.mean()), "sens_flag": bool(not SENS_RANGE[0] <= sens.mean() <= SENS_RANGE[1]),
                    "datasheet_pct_per_k": ph.ratings().glycol_pct_per_k_colder, "model_cop_35c": eer35,
                    "datasheet_eer_35c": ph.ratings().eer_at_35c, "hours_load_over_capacity": int((q > cap).sum()),
                    "b0_kw": float(p_main[names.index("b0")]), "fans_rated_kw": ph.ratings().store_fans_heaters_kw},
        "lomo": lomo, "rolling": roll, "fold_beats_persistence": int(fold_beats), "n_lomo_folds": len(lomo["folds"]),
        "passes": passes, "all_pass": bool(all(passes.values())),
        "pilot_published": pd.read_csv(WORK / "shore-fair-test-results.csv").query(
            "inputs == 'as given' and split.str.startswith('random')", engine="python").iloc[0][["rmse_kw", "cv_rmse_pct"]].astype(float).to_dict(),
        "after": after, "sensitivity": sens_rows, "split_eta": split_row, "better_variants": better,
        "glycol_check": gcheck,
        "rules": {"ident_half_width": IDENT_HALF_WIDTH, "ident_corr": IDENT_CORR, "ident_shift": IDENT_SHIFT,
                  "pass_cv": PASS_CV, "pass_nmbe": PASS_NMBE, "pass_persist_folds": PASS_PERSIST_FOLDS,
                  "cop_range": COP_RANGE, "sens_range": SENS_RANGE, "select_improve": SELECT_IMPROVE,
                  "dte": DTE, "dtc": DTC, "n_boot": N_BOOT},
        "departures": [
            "The fair pilot is scored on hourly data (the plan's baselines are hourly); Shore tested it on 15-minute readings.",
            "Tank gain inside Q_known keeps step 1's use of the measured supply temperature (fixed from step 1, as the "
            "plan requires); only COP uses the setpoint. The tank term is under 1 % of the load.",
        ],
    }
    res["text"] = texts(res)
    return res


def texts(res: dict) -> dict:
    idn, ps, phx, pm = res["identifiability"], res["passes"], res["physics"], res["lomo"]["pooled"]
    labels = {"cv_rmse": f"held-out CV(RMSE) ≤ {res['rules']['pass_cv']:g} %",
              "nmbe": f"held-out NMBE within ±{res['rules']['pass_nmbe']:g} %",
              "beats_persistence_folds": f"beats persistence in ≥ {res['rules']['pass_persist_folds']} of {res['n_lomo_folds']} folds",
              "beats_fair_pilot_pooled": "beats the fair pilot, pooled",
              "no_parameter_on_bound": "no parameter on a bound",
              "cop_in_range": f"COP within {res['rules']['cop_range'][0]:g}-{res['rules']['cop_range'][1]:g} in every fitted hour"}
    failed = [labels[k] for k, v in ps.items() if not v]

    bnd = res["bounds"]

    def num(v):
        return "0" if abs(v) < 1e-6 else f"{v:.3g}"

    def pstr(n):
        d = idn[n]
        unit = {"eta": "", "ua": " kW/K", "b0": " kW"}[n]
        lo_b, hi_b = bnd[n]
        tag = (" (on its lower bound)" if n in res["on_bound"] and abs(d["value"] - lo_b) < abs(d["value"] - hi_b) else
               " (on its upper bound)" if n in res["on_bound"] else
               " (its bootstrap range reaches the bound)" if d["ci"][1] >= hi_b - 1e-6 or d["ci"][0] <= lo_b + 1e-6 else "")
        if d["identified"] and n not in res["on_bound"]:
            return f"{n} = {num(d['value'])}{unit}, 95 % range {num(d['ci'][0])}-{num(d['ci'][1])}{tag}"
        vals = [d["ci"][0], d["ci"][1]] + [v[n] for v in res["load_shift_fits"].values()] + \
               [r["params"][n] for r in res["sensitivity"] if n in r["params"]]
        fail = [k for k, ok in d["checks"].items() if not ok] + (["on a bound"] if n in res["on_bound"] else [])
        return (f"{n} = {num(d['value'])}{unit}{tag}: not identified (failed: {', '.join(fail)}); across the bootstrap and "
                f"the sensitivity runs it ranges {num(min(vals))}-{num(max(vals))}{unit}")

    return {
        "verdict": ("Passes every pre-registered criterion." if res["all_pass"] else
                    "Does not pass the pre-registered criteria: fails " + "; ".join(failed) + "."),
        "params": "; ".join(pstr(n) for n in res["names"]) + "."
                  + ("" if res["all_pass"] else " These values belong to a model form that fails the pre-registered "
                     "physics checks, so even the parameters that pass the identifiability rules describe that form, not "
                     "the plant's true efficiency."),
        "fit": (f"Held-out (leave one month out, {res['n_lomo_folds']} folds): CV(RMSE) {pm['model']['cv_rmse_pct']:.1f} %, "
                f"NMBE {pm['model']['nmbe_pct']:+.1f} %, daily-energy CV {pm['model']['daily_cv_pct']:.1f} %. Same hours: "
                f"persistence {pm['persistence']['cv_rmse_pct']:.1f} %, fair pilot {pm['fair pilot']['cv_rmse_pct']:.1f} %. "
                f"The model beats persistence in {res['fold_beats_persistence']} of {res['n_lomo_folds']} months."),
        "physics": (f"COP in the fitted hours runs {phx['cop_min']:.2f}-{phx['cop_max']:.2f} (median {phx['cop_median']:.2f}); "
                    f"{phx['hours_cop_above_max']} hours above {res['rules']['cop_range'][1]:g}. "
                    f"Implied electricity sensitivity to the glycol setpoint: {phx['sens_pct_per_k_mean']:.1f} % per K, against "
                    f"about {phx['datasheet_pct_per_k']:g} % in the datasheet"
                    + (" (outside the flagged range)." if phx["sens_flag"] else ".")
                    + f" Model COP at 35 °C outdoor and the old setpoint: {phx['model_cop_35c']:.2f}, against a datasheet EER "
                    f"of {phx['datasheet_eer_35c']:g} whose glycol conditions are unknown (A23). Hours where the modelled load "
                    f"exceeds the rated capacity: {phx['hours_load_over_capacity']}."),
        "season": season_text(res),
        "after": (f"After 20 Jul the model fitted before the change runs {res['after']['nmbe_pct_with_pre_model']:+.1f} % NMBE "
                  "(positive = it predicts more than the meter). A refit on the hours after gives "
                  + ", ".join(f"{k} {v:.3g}" for k, v in res["after"]["params_refit_post"].items())
                  + f"; the all-year fit with separate η gives η after ÷ η before = {res['split_eta']['eta_ratio_post_to_pre']:.3f}. "
                  "This is a parameter shift, not an estimate of the saving: the load, mix and weather also changed, and "
                  "Deep water owns the saving."),
        "selection": (("Variants more than " + f"{100 * res['rules']['select_improve']:.0f} % better on held-out CV(RMSE): "
                       + ", ".join(res["better_variants"]) + ". The main case stays main unless Farhad decides otherwise.")
                      if res["better_variants"] else
                      f"No variant is more than {100 * res['rules']['select_improve']:.0f} % better on held-out CV(RMSE); the main "
                      "case stands."),
    }


def season_text(res: dict) -> str:
    f = pd.DataFrame([{"fold": r["fold"], "nmbe": r["model"]["nmbe_pct"]} for r in res["lomo"]["folds"]])
    winter = f[f.fold.str[-2:].isin(["12", "01", "02"])]
    summer = f[f.fold.str[-2:].isin(["05", "06"])]
    return (f"Held-out bias by month runs from {f.nmbe.min():+.1f} % to {f.nmbe.max():+.1f} %: "
            f"{winter.nmbe.mean():+.1f} % on average in Dec-Feb and {summer.nmbe.mean():+.1f} % in May-Jun. "
            + ("The model predicts too little electricity in cold months and too much in warm ones: its efficiency rises "
               "too steeply as the weather cools, and the base load and envelope terms absorb what they can of that."
               if winter.nmbe.mean() < -5 and summer.nmbe.mean() > 5 else "No clear seasonal pattern in the bias."))


def table(rows, fmt: dict, cols: list[str]) -> str:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(fmt.get(c, "{}").format(r[c]) if not (isinstance(r[c], float) and np.isnan(r[c]))
                                     else "–" for c in cols) + " |")
    return "\n".join(out)


def render(res: dict) -> str:
    tx, ru, idn = res["text"], res["rules"], res["identifiability"]
    fold_rows = []
    for kind in ("lomo", "rolling"):
        for f in res[kind]["folds"]:
            fold_rows.append({"test": kind.replace("lomo", "leave one month out").replace("rolling", "rolling origin"),
                              "fold": f["fold"], "hours": f["test_hours"], "model": f["model"]["cv_rmse_pct"],
                              "persistence": f["persistence"]["cv_rmse_pct"], "fair pilot": f["fair pilot"]["cv_rmse_pct"],
                              "model NMBE": f["model"]["nmbe_pct"], "model daily CV": f["model"]["daily_cv_pct"]})
    pooled_rows = [{"model": k, **{m: res["lomo"]["pooled"][k][m] for m in ["rmse_kw", "mae_kw", "cv_rmse_pct", "nmbe_pct",
                                                                         "daily_cv_pct", "daily_bias_pct"]}}
                   for k in ("model", "persistence", "fair pilot")]
    id_rows = [{"parameter": n, "value": d["value"], "lo": d["ci"][0], "hi": d["ci"][1], "half-width": 100 * d["half_width_rel"],
                "max |corr|": d["max_abs_corr"], "max shift": 100 * d["max_shift_rel"],
                "precision": "pass" if d["checks"]["precision"] else "fail",
                "separation": "pass" if d["checks"]["separation"] else "fail",
                "stability": "pass" if d["checks"]["stability"] else "fail",
                "identified": "yes" if d["identified"] else "no"} for n, d in idn.items()]
    pass_rows = [{"criterion": k, "result": "pass" if v else "FAIL"} for k, v in res["passes"].items()]
    sens = [{"variant": r["variant"], "held-out CV(RMSE) %": r["cv_rmse_pct"], "NMBE %": r["nmbe_pct"],
             "parameters": ", ".join(f"{k} {v:.3g}" for k, v in r["params"].items())} for r in res["sensitivity"]]
    g = res["glycol_check"]
    f1 = {"model": "{:.1f}", "persistence": "{:.1f}", "fair pilot": "{:.1f}", "model NMBE": "{:+.1f}", "model daily CV": "{:.1f}"}
    return "\n".join([
        "# Shallows, step 3: the M4 physics model", "",
        f"Generated by `work/shallows-m4-model.py`, implementing the plan pre-registered in `work/shallows-step3-plan.md` "
        f"(commit `{res['plan_commit']}`, committed before this analysis). Every number and verdict is read from "
        "`work/shallows-m4-results.json`. Thermal quantities (kW of cooling) and M4 (kW electric) meet only through COP.", "",
        f"## Verdict: {tx['verdict']}", "",
        tx["fit"], "", tx["params"], "",
        "## 1. Model", "",
        "```latex", r"P^{M4}_t = \frac{Q^{known}_t + UA\cdot\max(0,T^{out}_t-T_{store}) + B_0}{\eta\,\dfrac{T^{set}_t-\Delta T_e}{(T^{out}_t+\Delta T_c)-(T^{set}_t-\Delta T_e)}}", "```", "",
        f"Approaches fixed at ΔT_e = {ru['dte']:g} K, ΔT_c = {ru['dtc']:g} K (A38); temperatures in kelvin. T_set is the "
        f"setpoint (A40). Fitted on {res['n_fit_hours']:,} hours before 20 Jul by bounded nonlinear least squares from "
        f"{res['n_starts']} starting points; other starts reaching a different optimum: {res['alt_optima']}.", "",
        "## 2. Identifiability", "",
        f"Rules fixed in the plan: 95 % range half-width ≤ {100 * ru['ident_half_width']:.0f} % (day bootstrap, {ru['n_boot']} "
        f"resamples); |correlation| with the other parameters < {ru['ident_corr']:g}; shift ≤ {100 * ru['ident_shift']:.0f} % "
        "when the known load is scaled ×0.9 / ×1.1 and the cold-store term ×0.74 / ×1.5.", "",
        table(id_rows, {"value": "{:.4g}", "lo": "{:.4g}", "hi": "{:.4g}", "half-width": "{:.0f} %", "max |corr|": "{:.2f}",
                        "max shift": "{:.0f} %"},
              ["parameter", "value", "lo", "hi", "half-width", "max |corr|", "max shift", "precision", "separation",
               "stability", "identified"]), "",
        "Bootstrap correlations: " + ", ".join(f"{k} {v:+.2f}" for k, v in res["boot_corr"].items()) + ".", "",
        "Refits under load errors: " + "; ".join(f"{k}: " + ", ".join(f"{n} {v:.3g}" for n, v in p.items())
                                                for k, p in res["load_shift_fits"].items()) + ".", "",
        "## 3. Validation", "",
        "Pooled over the leave-one-month-out folds, all models on identical held-out hours:", "",
        table(pooled_rows, {"rmse_kw": "{:.1f}", "mae_kw": "{:.1f}", "cv_rmse_pct": "{:.1f}", "nmbe_pct": "{:+.1f}",
                            "daily_cv_pct": "{:.1f}", "daily_bias_pct": "{:+.1f}"},
              ["model", "rmse_kw", "mae_kw", "cv_rmse_pct", "nmbe_pct", "daily_cv_pct", "daily_bias_pct"]), "",
        f"The pilot as published (random split, future glycol reading) reported RMSE {res['pilot_published']['rmse_kw']:.1f} kW, "
        f"CV(RMSE) {res['pilot_published']['cv_rmse_pct']:.1f} % on 15-minute readings; it is not comparable and is shown "
        "only for reference.", "",
        "Fold by fold, CV(RMSE) % (and the model's NMBE and daily-energy CV):", "",
        table(fold_rows, f1, ["test", "fold", "hours", "model", "persistence", "fair pilot", "model NMBE", "model daily CV"]), "",
        "Pre-registered pass criteria:", "",
        table(pass_rows, {}, ["criterion", "result"]), "",
        "## 4. Physics checks", "", tx["physics"], "", tx["season"], "",
        "## 5. After 20 Jul (descriptive)", "", tx["after"], "",
        "## 6. Sensitivity runs", "",
        table(sens, {"held-out CV(RMSE) %": "{:.1f}", "NMBE %": "{:+.1f}"}, ["variant", "held-out CV(RMSE) %", "NMBE %", "parameters"]), "",
        tx["selection"], "",
        "## 7. Glycol ΔT check (design-flow reference, not measured flow)", "",
        f"Daily model load ÷ (ΔT × {ph.glycol_kw_per_k():.2f} kW/K): before 20 Jul {g['before']['ratio_model_to_dt_design']:.2f} "
        f"(r = {g['before']['corr']:.2f}, {g['before']['days']} days); after {g['after']['ratio_model_to_dt_design']:.2f} "
        f"(r = {g['after']['corr']:.2f}, {g['after']['days']} days). A ratio away from 1 is expected: the 105 m³/h design flow "
        "is a reference, and step 2 left the flow question inconclusive. Not used in fitting.", "",
        "## 8. Departures from the plan", "",
        *[f"- {d}" for d in res["departures"]], ""])


def main() -> None:
    res = compute()
    RESULTS.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    (WORK / "shallows-m4-model.md").write_text(render(json.loads(RESULTS.read_text())) + "\n", encoding="utf-8")
    print("wrote work/shallows-m4-results.json, work/shallows-m4-model.md")


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
