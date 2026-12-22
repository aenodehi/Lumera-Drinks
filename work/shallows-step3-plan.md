# Shallows, step 3 plan: the M4 physics model

**Status:** pre-registered. Written and committed on Tue 22 Dec 2026 **before any step-3 analysis was run**. The code
will implement this plan as written; any departure will be listed in the step-3 report under "Departures from the
plan", with its reason. Approved scope: Farhad, 22 Dec 2026.

**Goal:** a model of chiller electricity (M4, kW electric) that an experienced refrigeration engineer can understand,
challenge, reproduce and trust: thermal load first, then efficiency, then electricity, with honest uncertainty.

**Out of scope here:** the size of any saving after 20 Jul (Deep water), hot-weather capacity (step 4), the one-day
plan (step 5).

## 1. Model

Thermal and electrical quantities stay separate. They meet only in layer 3.

**Layer 1: thermal load (kW of cooling)**

```latex
Q_t = Q^{known}_t + UA \cdot \max(0,\ T^{surr}_t - T_{store}) + B_0
```

- `Q_known` is fixed from step 1 and not refitted: plate cooler (delay 0 h) + cold-store product heat (delay 3 h) +
  tank gain. These are the delays chosen by held-out fit in step 1 (A33).
- `T_surr` is outdoor air in the main case (A17). `T_store` is the 3 °C setpoint.
- `B_0` is the base load: pipes (A19), cold-store fans and door heaters (A20) and other gains.

**Layer 2: efficiency (main form: Carnot fraction)**

```latex
COP_t = \eta \cdot \frac{T^{evap}_t}{T^{cond}_t - T^{evap}_t}, \qquad
T^{evap}_t = T^{set}_t - \Delta T_e, \qquad T^{cond}_t = T^{out}_t + \Delta T_c \quad [\text{K}]
```

- `T_set` is the glycol supply **setpoint** (−2.0 °C before 20 Jul 06:00, −1.0 °C after), not the measured supply.
  It is known before each hour, so it is not a leak.
- The approach temperatures are fixed, not fitted: evaporator `ΔT_e = 5 K`, condenser `ΔT_c = 10 K` (A38). They are
  varied in the sensitivity runs.
- `η` (overall efficiency against Carnot) is the only efficiency parameter fitted.

**Layer 3: electricity**

```latex
P^{M4}_t = \frac{Q_t}{COP_t} + \varepsilon_t
```

M4 includes compressors and condenser fans; both are absorbed in `η`. Part-load effects are not modelled (A41).

**Layer 4: capacity.** This is not used in the fit. Step 4 checks that `Q_t ≤ Q_available(T_out)`, and step 3 reports
how many hours exceed it.

## 2. Parameters, bounds and fitting

| Parameter | Meaning | Bounds | Notes |
|---|---|---|---|
| η | efficiency against Carnot | 0.15 – 0.80 | |
| UA | cold-store envelope, kW per K | 0 – 5 | |
| B₀ | base load, kW thermal | 0 – 150 | step 2's linear model implied about 63 kW |

- **Method:** constrained nonlinear least squares (`scipy.optimize.least_squares`, bounded) on hourly M4.
- **Data:** hours before 20 Jul 06:00 with `fit_ok` and outdoor temperature present. That means the fault week, the
  unseen day, the 11 Feb gap and the stuck-sensor weeks are all excluded.
- **Starting points:** a grid of starts. The best fit is reported, together with whether other starts reach a
  different optimum.

## 3. Identifiability (decided before any number is seen)

`η` scales every unit of load, so an error in `Q_known` passes straight into `η`. `η` is reported as a single number
only if **all three** of these hold:

1. **Precision:** the day-block bootstrap (500 resamples of whole days) gives a 95 % range for `η` whose half-width
   is at most 15 % of its value.
2. **Separation:** the bootstrap correlation between `η` and `B₀`, and between `η` and `UA`, is below 0.9 in
   absolute value.
3. **Stability under the load error:** refitting with `Q_known` scaled by 0.9 and by 1.1, and with only the
   cold-store term scaled across step 1's range (0.74 – 1.50), moves `η` by at most 15 %.

If any check fails, `η` is reported **as a range, labelled "not identified"**, together with the check that failed.
The same three tests are applied to `UA` and `B₀`.

**Reference values, never fitted:**
- The datasheet EER of 2.5 at 35 °C. Its glycol conditions are unknown (A23), so it is compared only as a rough
  point.
- About +3 % electricity per °C colder glycol. The model's implied sensitivity, d ln P / dT_set, is reported next to
  it as a physics check. A value outside 1.5 – 6 %/K is flagged, but does not cause a failure.

## 4. Validation (all before 20 Jul unless stated)

| Test | Design | Metric |
|---|---|---|
| Blocked monthly holdout | leave one month out, Dec–Jun (July has under 50 usable hours, A27); refit on the other months | hourly RMSE, MAE, bias %, CV(RMSE); daily energy CV and bias |
| Rolling origin | train on 1 Dec up to the start of each month, test that month: Feb, Mar, Apr, May, Jun–20 Jul | as above |
| Day-block bootstrap | 500 resamples of whole days | 95 % ranges for parameters and metrics |
| Persistence baseline | last hour's mean M4, on identical timestamps | same metrics |
| Pilot, fair version | Shore's hour-ahead pilot (no future glycol), refitted on the same training months, on identical timestamps | same metrics |
| Pilot, as published | reported separately, never mixed with the fair comparison, because it used a future glycol reading | its own numbers |

All models are scored on the **same held-out hours**. Our model uses only information known before each hour:
planned production (the batch timing, A13), the setpoint, and outdoor temperature as a perfect forecast (A14,
stated as optimistic).

**Pass criteria** (from ASHRAE Guideline 14 for hourly models, plus our own):
1. Held-out hourly CV(RMSE) ≤ 30 % and held-out NMBE within ±10 %, pooled over the monthly folds.
2. Lower held-out RMSE than persistence in at least 4 of the 6 folds, and lower pooled RMSE than the fair pilot.
3. Physical sense: no fitted parameter sits on a bound; COP between 1.5 and 8 in every fitted hour.

The report states pass or fail for each criterion. A failure is reported as a failure, not tuned away.

**After 20 Jul (descriptive only, not a saving):** the model fitted before the change is applied to the hours after
it. This reports whether its residuals shift and whether a refit after the change moves `η` or `B₀`. It is labelled
"parameter shift, not an estimate of the saving". Deep water owns the saving.

## 5. Sensitivity runs (each reported; none replaces the main case)

| Variant | Values |
|---|---|
| Cold-store surroundings (A17) | outdoor air (main); fixed 20 °C |
| Cold-store delay | 3 h (main); same hour |
| Plate delay | 0 h (main); 0.5 h |
| Approach temperatures | ΔT_e 2, 5, 8 K × ΔT_c 7, 10, 13 K |
| COP form | Carnot fraction (main); datasheet-shaped: COP = c₀ · (1 + 0.03 (T_set − T_ref)) · (1 − c₁ (T_out − 15)), with c₀ and c₁ fitted |
| Operations term | none (main); + B₁ × staffed hours (step 1's inconclusive excess) |
| Load scale | Q_known × 0.9, 1.0, 1.1; cold-store term × 0.74, 1.0, 1.5 |
| Efficiency after 20 Jul | one η (main); separate η before and after 20 Jul |

**Selection rule:** the main specification is fixed above. If a variant improves pooled held-out CV(RMSE) by more
than 5 % relative to the main case, the report says so and names it, but the main case stays main unless Farhad
decides otherwise.

## 6. Glycol ΔT as a loose, independent check

Daily model load `Q_t` is compared with ΔT × the design flow factor (108.15 kW/K, a reference value, not a measured
flow), before and after 20 Jul separately. The comparison is descriptive (ratio and correlation) and is not used in
fitting, because step 2 found the flow question inconclusive.

## 7. Deliverables and quality gates

- `work/shallows-m4-model.py` writes `work/shallows-m4-results.json` (every number and verdict) and
  `work/shallows-m4-model.md`, which is rendered only from that results file.
- `tests/test_shallows_m4.py`:
  - unit tests of the COP formula, including the temperature units (K);
  - recovery of known parameters from synthetic data with noise;
  - a no-leak test of the monthly holdout (a corrupted held-out month must not change its fit);
  - a check that baselines use identical timestamps;
  - a check that every report number and verdict matches the results file.
- `make all` reproduces identical outputs, and `data/` is unchanged.
- At the end of step 3: an independent fresh-context review, saved to `ai-record/`, before step 4.

## 8. Assumptions registered with this plan

A38 (approach temperatures), A39 (COP form), A40 (setpoint rather than measured supply), A41 (no part-load model) and
A42 (pass criteria). See `work/assumptions.md`.
