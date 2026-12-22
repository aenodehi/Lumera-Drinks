"""Step 3, the M4 physics model: equations and units, parameter recovery, no leak in validation, identical
timestamps for baselines, and a report that only repeats its results file."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
spec = importlib.util.spec_from_file_location("m4model", WORK / "shallows-m4-model.py")
m4 = importlib.util.module_from_spec(spec)
sys.modules["m4model"] = m4
spec.loader.exec_module(m4)


@pytest.fixture(scope="module")
def res():
    p = WORK / "shallows-m4-results.json"
    if not p.exists():
        pytest.skip("run `make shallows-m4` first")
    return json.loads(p.read_text())


@pytest.fixture(scope="module")
def data():
    h = m4.load()
    X = m4.inputs(h)
    y = h.m4_kw.to_numpy()
    pre = h.fit_ok.to_numpy() & np.isfinite(h.outdoor_temp_c.to_numpy()) & np.isfinite(y) & \
        (h.plant_time < m4.CHANGE).to_numpy()
    return h, X, y, pre


# --- equations and units ---------------------------------------------------------------------------------------
def test_cop_carnot_in_kelvin():
    # η 0.5, setpoint −2 °C, outdoor 20 °C, approaches 5 K / 10 K: T_evap 266.15 K, T_cond 303.15 K
    assert m4.cop_carnot(0.5, -2.0, 20.0, 5.0, 10.0) == pytest.approx(0.5 * 266.15 / 37.0)


def test_cop_falls_with_outdoor_and_rises_with_setpoint():
    assert m4.cop_carnot(0.4, -2, 30) < m4.cop_carnot(0.4, -2, 10)
    assert m4.cop_carnot(0.4, -1, 20) > m4.cop_carnot(0.4, -2, 20)


def test_datasheet_cop_uses_3_pct_per_k():
    assert m4.cop_datasheet(3.0, 0.0, -1.0, 15.0, -2.0) == pytest.approx(3.0 * 1.03)


def test_setpoint_switches_at_the_change():
    import pandas as pd
    t = pd.Series(pd.to_datetime(["2026-07-20 05:00", "2026-07-20 06:00"]))
    assert list(m4.setpoint_c(t)) == [-2.0, -1.0]


def test_electricity_is_load_over_cop(data):
    h, X, y, pre = data
    s = m4.Spec()
    p = np.array([0.4, 1.0, 50.0])
    Xs = m4.sub(X, pre)
    assert np.allclose(s.predict(p, Xs), s.thermal(p, Xs) / s.cop_of(p, Xs))


# --- parameter recovery with noise -----------------------------------------------------------------------------
def test_recovers_known_parameters_from_noisy_synthetic_data(data):
    h, X, y, pre = data
    s = m4.Spec()
    true = np.array([0.45, 1.5, 40.0])
    Xs = m4.sub(X, pre)
    rng = np.random.default_rng(3)
    y_syn = s.predict(true, Xs) * (1 + 0.03 * rng.standard_normal(pre.sum()))
    got = s.fit(Xs, y_syn)
    assert got[0] == pytest.approx(true[0], rel=0.05)
    assert got[2] == pytest.approx(true[2], rel=0.15)


# --- no leak in the monthly holdout ----------------------------------------------------------------------------
def test_holdout_fold_does_not_see_its_month(data, res):
    h, X, y, pre = data
    s = m4.Spec()
    p0 = np.array([res["params"][n] for n in res["names"]])
    target = "2026-03"
    clean = {f["fold"]: f["params"] for f in m4.validate(h, X, y, pre, s, "lomo", p_start=p0, with_baselines=False)["folds"]}
    y2 = y.copy()
    y2[(h.month == target).to_numpy()] *= 3.0                      # wreck the held-out month
    dirty = {f["fold"]: f["params"] for f in m4.validate(h, X, y2, pre, s, "lomo", p_start=p0, with_baselines=False)["folds"]}
    assert np.allclose(clean[target], dirty[target])
    assert not np.allclose(clean["2026-04"], dirty["2026-04"])     # other folds do train on it


# --- baselines on identical timestamps --------------------------------------------------------------------------
def test_baselines_scored_on_identical_hours(res):
    for kind in ("lomo", "rolling"):
        for f in res[kind]["folds"]:
            assert f["model"]["n"] == f["persistence"]["n"] == f["fair pilot"]["n"] == f["test_hours"]
        p = res[kind]["pooled"]
        assert p["model"]["n"] == p["persistence"]["n"] == p["fair pilot"]["n"]


def test_validation_only_before_change(res):
    folds = [f["fold"] for f in res["lomo"]["folds"]]
    assert all(m < "2026-07" for m in folds)


# --- pre-registration and reporting -------------------------------------------------------------------------------
def test_plan_committed_before_the_model():
    plan_commit = m4.PLAN_COMMIT
    shown = subprocess.run(["git", "-C", str(ROOT), "show", f"{plan_commit}:work/shallows-step3-plan.md"],
                           capture_output=True, text=True)
    if shown.returncode != 0:
        pytest.skip("git history not available")
    assert "pre-registered" in shown.stdout
    model_in_plan_commit = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{plan_commit}:work/shallows-m4-model.py"],
                                          capture_output=True)
    assert model_in_plan_commit.returncode != 0                     # the model did not exist when the plan was committed


def test_report_matches_results(res):
    md = (WORK / "shallows-m4-model.md").read_text()
    for v in res["text"].values():
        assert v in md, v[:60]
    for k, v in res["passes"].items():
        assert f"| {k} | {'pass' if v else 'FAIL'} |" in md
    assert res["plan_commit"] in md
    assert ("Passes every" in res["text"]["verdict"]) == res["all_pass"]
