"""The fair test must reproduce the pilot's report and keep the test before the change."""
from pathlib import Path

import pandas as pd
import pytest

WORK = Path(__file__).resolve().parents[1] / "work"


@pytest.fixture(scope="module")
def res():
    p = WORK / "shore-fair-test-results.csv"
    if not p.exists():
        pytest.skip("run `make shore-fair-test` first")
    return pd.read_csv(p)


def test_pilot_reproduced(res):
    r = res[(res.inputs == "as given") & res.split.str.startswith("random")].iloc[0]
    assert (r.n_train, r.n_test) == (11575, 2894)
    assert r.rmse_kw == pytest.approx(12.3, abs=0.05)
    assert r.r2 == pytest.approx(0.934, abs=0.0005)
    assert r.glycol_coef == pytest.approx(24.5963, abs=1e-3)


def test_fair_inputs_have_no_future_glycol():
    src = (WORK / "shore-fair-test.py").read_text()
    ahead = src.split('"hour-ahead":')[1].split("]")[0]
    assert "next" not in ahead and "prev" in ahead


def test_fair_error_larger_than_report(res):
    fair = res[(res.inputs == "hour-ahead") & (res.split == "by date")].iloc[0]
    assert fair.rmse_kw > 12.3


def test_test_period_after_training_and_before_change(res):
    d = res[res.split == "by date"].copy()
    for c in ["train_last", "test_first", "test_last"]:
        d[c] = pd.to_datetime(d[c])
    fit = d[d.n_train > 0]
    assert (fit.train_last < fit.test_first).all()
    assert (d.test_last < pd.Timestamp("2026-07-20 06:00")).all()


def test_data_folder_untouched():
    data = Path(__file__).resolve().parents[1] / "data"
    assert not list(data.rglob("__pycache__")), "a script wrote into data/"


def test_rolling_origin_folds_honest():
    p = WORK / "shore-fair-test-rolling.csv"
    if not p.exists():
        pytest.skip("run `make shore-fair-test` first")
    ro = pd.read_csv(p, parse_dates=["test_first", "test_last", "train_last"])
    fit = ro[ro.n_train > 0]
    assert (fit.train_last < fit.test_first).all()
    assert (ro.test_last < pd.Timestamp("2026-07-20 06:00")).all()
    assert ro["test month"].nunique() == 5
