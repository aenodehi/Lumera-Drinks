# Assumptions register

Every assumption made in this work, with its source and what breaks if it is wrong. Code refers to these IDs.
Status: **open** = not yet tested · **tested** = checked against data (result given) · **replaced** = no longer used.

| ID | Assumption | Value | Source | Why | Impact if wrong | Used in | Status |
|---|---|---|---|---|---|---|---|
| A1 | Plant clock follows the stated DST dates; in the repeated hour on 25 Oct the first rows in file order are summer time | 29 Mar fwd, 25 Oct back | data/README.txt; file order checked | One time per reading for joins | Two hours swapped on one Sunday night; negligible | shore-clean.py | tested: 8 duplicate rows, in order |
| A2 | M4 kW is the average over the 15 min starting at the timestamp, so an hourly mean of kW = kWh in that hour | — | data/README.txt | Converts power to energy | Energy totals off by a constant factor | shore-clean.py, all later stages | open |
| A3 | Each batch is cooled at a steady rate over its running minutes (stop period excluded) | litres / run_min | batch-log.csv | Batch log gives intervals, not hours | Hourly load slightly misplaced within a batch; daily totals unaffected | shore-clean.py, shore-profile.py | tested: rate is 13,333 L/h for most batches (profile A7) |
| A4 | Drink specific heat | 4.0 kJ/(L·K) | equipment-ratings.xlsx | Physics heat estimate | Heat scales proportionally | shore-profile.py; Shallows | open |
| A5 | Plate cooler: in 32 °C; out 2 °C for glass and can, 18 °C for PET | 32 / 2 / 18 °C | equipment-ratings.xlsx; product engineer | Heat per litre by format | Mix effect over- or understated | shore-clean.py, shore-profile.py | tested: data ratio 3.4 ± 2.1 vs physics 4.2 (profile T1) |
| A6 | Glass and can enter the cold store at about 30 °C and are cooled to the 3 °C setpoint; heat counted in the hour packed | 30 → 3 °C; 4.5 / 4.05 kJ/(L·K) | equipment-ratings.xlsx | Cold-store load from production | Hourly timing of store load wrong (it is spread over hours); daily total about right | shore-profile.py | open |
| A7 | Glycol flow is constant at the design value | 105 m³/h | equipment-ratings.xlsx (pump curve) | Turns glycol ΔT into cooling kW | Doubtful before 20 Jul: a leaking bypass changes flow through the chillers. Cooling estimates from ΔT may be biased before the repair | shore-profile.py; Shallows check | open, high risk |
| A8 | Outdoor °C in the stuck window is unknown; main analysis treats it as missing. The rebuilt series (RH, solar, hour) is for sensitivity only | — | profile K1; data log | Avoid inventing weather at the change date | If the missing weeks matter, results must say so | shore-clean.py; Deep | tested: rebuild RMSE 1.5–3.2 °C, reads too cool in heat waves |
| A9 | Hours where M4 has fewer than four 15-min readings have no hourly M4 | 6 hours on 11 Feb | data log | Do not invent the target | None material | shore-clean.py | tested |
| A10 | Fault week (9–15 Nov) is not normal operation and is excluded from fitting | 7 days | README; profile K5 | Avoid learning a broken plant | A few normal days lost | shore-clean.py (`fit_ok`) | tested: supply ≈ 0 °C that week |
| A11 | Sundays are real operation (cold store only) and stay in the data | — | profile A4 | Base load of the plant | — | shore-clean.py | tested: M4 ≈ 680 kWh on Sundays |
| A12 | The plate cooler and the cold store use the same glycol loop and the same chillers as M4 | — | product engineer; planning note | Production heat drives M4 | Load model incomplete | shore-profile.py; Shallows | tested: r(M4, physics heat) = 0.92 hourly |
| A13 | Hourly litres packed equal the plan known before the hour | — | Nell plans the week ahead | Lets a fair test use production as a known input | Plans differ a little from what is packed: fair errors slightly optimistic | shore-fair-test.py | open |
| A14 | Day-ahead test uses measured outdoor °C as a perfect forecast | — | — | No forecast archive in the data | Real forecast error adds to the day-ahead error | shore-fair-test.py | open |
