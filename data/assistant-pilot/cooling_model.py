# Cooling energy model for Lumera Drinks
# Written by the assistant pilot, May 2026. Version 2 (28 Sep 2026): saving check added.
#
# Predicts the chiller meter (M4, kW, every 15 minutes) from outdoor temperature,
# litres packed and the glycol return temperature.
#
# Usage:  python cooling_model.py [data_folder]
#         (data_folder is the folder with the BMS and production files; default: the folder above this one)

import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

args = [a for a in sys.argv[1:] if not a.startswith("--")]
DATA = args[0] if args else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

loop = pd.read_csv(os.path.join(DATA, "bms-cooling-loop-15min.csv"), parse_dates=["timestamp"])
site = pd.read_csv(os.path.join(DATA, "bms-site-hourly.csv"), parse_dates=["timestamp"])
fill = pd.read_csv(os.path.join(DATA, "filling-hourly-by-format.csv"), parse_dates=["timestamp"])

# Put the hourly inputs on the 15-minute grid
fill["litres_packed"] = fill[[c for c in fill.columns if c.endswith("_l")]].sum(axis=1)
loop["hour"] = loop["timestamp"].dt.floor("h")
df = loop.merge(site[["timestamp", "outdoor_temp_c"]].rename(columns={"timestamp": "hour"}), on="hour", how="left")
df = df.merge(fill[["timestamp", "litres_packed"]].rename(columns={"timestamp": "hour"}), on="hour", how="left")

# Features
df["temp_sq"] = df["outdoor_temp_c"] ** 2                      # cooling demand rises faster than temperature
df["glycol_return_aligned"] = df["glycol_return_c"].shift(-1)  # align the return sensor with the energy reading
FEATURES = ["temp_sq", "litres_packed", "glycol_return_aligned"]
TARGET = "chillers_kw"
df = df.dropna(subset=FEATURES + [TARGET])

# Training data: all months available when the model was built
train = df[(df["timestamp"] >= "2025-12-01") & (df["timestamp"] < "2026-05-01")]
X_train, X_test, y_train, y_test = train_test_split(
    train[FEATURES], train[TARGET], test_size=0.2, random_state=42)

model = LinearRegression()
model.fit(X_train, y_train)
pred = model.predict(X_test)

r2 = r2_score(y_test, pred)
rmse = float(np.sqrt(mean_squared_error(y_test, pred)))
cv_rmse = 100 * rmse / y_test.mean()      # usual limit for hourly energy models: 30 %

# Saving check: the setpoint and valve change of 20 Jul 2026.
# Compare the meter with what the model expects for the same weather and production.
check = df[(df["timestamp"] >= "2026-08-10") & (df["timestamp"] < "2026-09-21")]
expected_mwh = model.predict(check[FEATURES]).sum() * 0.25 / 1000
actual_mwh = check[TARGET].sum() * 0.25 / 1000
saving = 100 * (1 - actual_mwh / expected_mwh)

print("Cooling energy model")
print(f"  training rows {len(X_train)}, test rows {len(X_test)} (1 Dec 2025 - 30 Apr 2026, random 80/20 split)")
print(f"  R2 {r2:.3f}   RMSE {rmse:.1f} kW   CV(RMSE) {cv_rmse:.1f} %")
for f, c in zip(FEATURES, model.coef_):
    print(f"  coefficient {f:24s} {c:9.4f}")
print(f"  intercept {model.intercept_:.2f}")
print("Saving check, 10 Aug - 20 Sep 2026")
print(f"  expected {expected_mwh:.1f} MWh   metered {actual_mwh:.1f} MWh   saving {saving:.1f} %")

if "--json" in sys.argv:
    print(json.dumps({
        "n_train": len(X_train), "n_test": len(X_test), "r2": round(r2, 3), "rmse": round(rmse, 1),
        "cv_rmse": round(cv_rmse, 1), "mean_kw": round(float(y_test.mean()), 1),
        "coef": [round(float(c), 4) for c in model.coef_], "intercept": round(float(model.intercept_), 2),
        "expected_mwh": round(expected_mwh, 1), "actual_mwh": round(actual_mwh, 1), "saving": round(saving, 1),
        "test_actual": [round(float(v), 1) for v in y_test.values[:1500]],
        "test_pred": [round(float(v), 1) for v in pred[:1500]],
    }))
