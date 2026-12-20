# Shore: summary

**Stage:** Shore (depth 1 of 4): clean the data and test the pilot model fairly. **Status:** done; independently reviewed; 24 tests pass.
**Rerun everything:** `make all` from the repo root. Every number below comes from a generated file, linked beside it. `tests/test_summary.py` checks that each one still matches its source.

## Headline results

1. **The pilot's 30.4 % saving is mostly an artefact.** The setpoint change raised the glycol return, which is one of the model's inputs. With a coefficient of +24.6 kW per °C, the model "expects" more power after 20 Jul even at the same load. Taking that shift out drops the saving to **9.7 %**, and that remainder is still confounded by the product mix. → [`shore-fair-test.md`](shore-fair-test.md) §6
2. **The pilot's accuracy does not hold up on a fair test.** Its reported RMSE of 12.3 kW used a random split and the glycol return 15 minutes in the future. Tested on unseen weeks with inputs known before each hour, the error is **44.7 kW** (CV(RMSE) 50.4 %, above the 30 % limit the report quotes). That is only a little better than the naive "same as last hour" forecast (47.1 kW). A rolling-origin test over the five months before the change tells the same story: the fair error is 49-57 % of the average reading in every month. → [`shore-fair-test.md`](shore-fair-test.md) §4–5, §7
3. **A first like-for-like look cannot tell the change from no change.** On production days with similar production heat, M4 changed **−2.4 %** (95 % range −8.5 to +3.3 %). A regression gives −1.6 % (−6.3 to +3.1 %). The datasheet expects about 3 % from a +1 °C setpoint. → [`shore-profile.md`](shore-profile.md) T4, K3
4. **Physics and data agree on what drives the chillers.** Physics-estimated production heat explains M4 far better than litres do (r = 0.91 vs 0.82, daily). The data says a glass/can litre costs 3.4 ± 2.1 times the chiller electricity of a PET litre; physics says 4.0 times. → [`shore-profile.md`](shore-profile.md) T1
5. **Glycol return is an effect of the load, not a cause of M4.** Adding it to a model takes credit for the load: the heat coefficient falls from 0.277 to 0.196. → [`shore-profile.md`](shore-profile.md) T2

## Findings in the data

| # | Finding | Why it matters | Source |
|---|---|---|---|
| K1 | Outdoor sensor stuck at 16.5 °C for 491 hours, 29 Jun–19 Jul, just before the change | Weather-normalised "before" periods lose their last three summer weeks | [`shore-profile.md`](shore-profile.md) K1 |
| K2 | Product mix shifted to PET from mid-August (glass/can 62.7 % of litres in June, 33.5 % in August) | The energy engineer's "same mix" before/after is not like for like | K2 |
| K3 | 135 kW is each chiller's electrical input; cooling is 2 × 340 kW | The product engineer's capacity limit rests on the wrong number | K3 |
| K4 | Cold store above 4 °C for 1902 hours, mostly while glass/can are packed; readings bunch at 4.4 °C | Greta's "4 °C at all times" may make a plan infeasible: decision needed before Open sea | K4 |
| K5 | BMS gap 11 Feb; chiller fault week 9–15 Nov | Excluded from fitting | K5 |

## Key decisions

| Decision | Choice | Source |
|---|---|---|
| DST | Continuous time `t` for joins and models; plant time kept for reports | [`shore-data-log.md`](shore-data-log.md) |
| Stuck outdoor sensor | Missing in the main analysis; a rebuilt series (from RH and solar, never from M4) only as a sensitivity check | data log; A8 |
| 11 Feb gap | M4 left missing, not filled | data log; A9 |
| Fault week, unseen day | Kept, flagged, excluded from fitting (`fit_ok`) | data log; A10 |
| Sundays, spikes, cold store above 4 °C | Kept: real operation, not errors | data log |
| Fair test | Train 1 Dec–30 Apr; test 1 May–20 Jul 05:45 (before the change); inputs known before each hour | [`shore-fair-test.md`](shore-fair-test.md) §3 |
| Model inputs from here on | Production heat (by format), weather, setpoint: yes. Glycol return, cold store °C: no | [`shore-profile.md`](shore-profile.md) step 4 |

All assumptions (A1–A15) are in [`assumptions.md`](assumptions.md).

## Tests

| File | Checks | Count |
|---|---|---|
| [`tests/test_raw_data.py`](../tests/test_raw_data.py) | Facts about the raw files the cleaning relies on | 7 |
| [`tests/test_clean.py`](../tests/test_clean.py) | One test per cleaning change: no lost rows or energy, DST days, flags, litres add up | 10 |
| [`tests/test_fair_test.py`](../tests/test_fair_test.py) | Pilot reproduced; no future inputs; test after training and before 20 Jul (single window and rolling folds); `data/` untouched | 6 |
| [`tests/test_summary.py`](../tests/test_summary.py) | Every number in this summary matches its source file | 1 |

## Review

An independent agent with no access to the working chat reran everything and recomputed the key numbers. It found no data leak or time-alignment error, and 11 smaller issues, all fixed. → [`ai-record/shore-independent-review.md`](../ai-record/shore-independent-review.md)

## Open questions carried forward

| Question | For | Stage |
|---|---|---|
| Did the leaking bypass valve change glycol flow before 20 Jul? (A7, high risk) | Imre | Shallows, Deep |
| Is 4.4 °C a control limit on the cold store? Is "4 °C at all times" a hard limit? | Greta, Imre | Open sea |
| EM-01 includes 44 kW of pumps: the energy engineer's before/after compares a different meter | — | Deep |
| How much of the remaining difference is the valve repair rather than the setpoint? | — | Deep |
