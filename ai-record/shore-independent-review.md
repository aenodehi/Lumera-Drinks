# Independent review of the Shore stage

**Date:** Sunday 20 Dec 2026 · **Branch reviewed:** `shore` at commit `151b3e5` · **Outcome:** all 11 findings fixed (see the last section)

## Who did it

- **Reviewer:** a separate Claude agent (general-purpose type, same model as the main assistant, Claude Opus 5.5), started from the main working session.
- **Independence:** it had **no access to the working chat**: no reasoning, no drafts, no hints about expected results. It saw only the repository and the two brief PDFs.
- **Tools:** a shell and file reading on the same machine. It worked on a **copy** of the repo (`/home/claude/review-copy`), kept its own scripts apart (`/home/claude/rv`), and could not change the branch.
- **Requested by:** Farhad (owner), at the end of Shore, before the pull request.
- **Duration:** about 5 minutes, 22 tool calls.

## What it was asked to do (the brief, verbatim)

> You are an independent reviewer. You have NOT seen how this work was produced; judge it only from the files. Do not fix anything; report only.
>
> Setup: copy the repo and work only in the copy. Never commit, push, or edit the original. Read the task brief first. This is a confidential hiring take-home: do not send any of it anywhere outside this machine.
>
> 1. Run `make all` in the copy. Does everything rebuild from `data/` and pass?
> 2. For each claim in `work/shore-profile.md` (K1–K5, T1–T4) and in `work/shore-fair-test.md`, check the code and the raw data behind it. Recompute key numbers independently with your own short scripts. Is each claim correct? Is there a bug, a data leak, an off-by-one in time alignment, a wrong unit, or a plausible alternative explanation the report ignores?
> 3. Check `work/shore-clean.py`: DST handling, no lost rows or energy, flags correct, the stuck-sensor window boundaries, the hourly M4 construction, the plate-cooler litre spreading.
> 4. Check `work/shore-fair-test.py`: is the "by date" test truly before 20 Jul 2026 06:00 and unseen in training? Are the "hour-ahead" inputs really known before each hour? Is the setpoint diagnostic (30.4 % → 9.7 %) computed and argued correctly, or overstated?
> 5. Is anything in `work/assumptions.md` unjustified, wrong, or missing? Is anything the brief asks for at the Shore depth missing?
> 6. Is the writing clear, honest about uncertainty, and free of claims the numbers don't support?
>
> Output: a one-paragraph verdict, a table of findings (severity, where, problem, evidence), and a list of what is verified correct.

## What it did

1. Copied the repo and read the brief and welcome note.
2. Ran `make all` in the copy: rebuilt in about 9 s, 20 tests passed, regenerated outputs identical to the committed ones.
3. Wrote its own scripts to recompute, from the raw files: the DST mapping, row and energy totals, hourly M4, the stuck window, the plate-cooler spreading, the pilot's numbers, every fair-test result, the 30.4 % → 9.7 % diagnostic, and the profile's tests T1–T4.
4. Read the code line by line for leaks and time-alignment errors, and compared each claim in the reports with its own numbers.

## Final result

**Verdict (reviewer's words, condensed):** the Shore stage holds up. Every headline number reproduced independently; no data leak; no time-alignment error. The weak points were in the profile's physics and causal reading. None changed a Shore conclusion.

### Findings

| # | Severity | Where | Problem | Evidence (reviewer's recomputation) |
|---|---|---|---|---|
| 1 | Medium | `shore-profile.py` `store_heat_kwh`; A6 | Cold-store heat includes 500 ml cans, but the ratings sheet says the store holds only 330 ml glass and 330 ml can | June heat 103.3 → 99.7 MWh; T4 like-for-like −3.5 % → −2.4 % |
| 2 | Medium | Profile K2 note | "July is partly August-like" is wrong: late July was glass/can-heavy; July's low share is the week of 6–12 Jul; the shift starts mid-August | Weekly glass/can share: to 12 Jul 22 %; to 19 Jul–2 Aug 67–69 %; to 16 Aug 34 %; to 30 Aug 13 % |
| 3 | Medium | Profile T4 | −3.5 % given without a range; bins disagree in sign; Q1 unbalanced; cannot be told from 0 | Bins −7.6 / +2.2 / −11.5 / +1.7 %; regression with an after-change term −1.6 % |
| 4 | Low | Profile K3 | Credits the saving to the setpoint alone, ignoring the bypass-valve repair the same morning | — |
| 5 | Low | Fair test §6 | M4 rise after 20 Jul blamed on heat and the stuck sensor only; more production load also explains it | Plate load 63.9 → 79.4 kWh/h; glass/can litres 450k → 660k |
| 6 | Low | A13; fair test §7 | "Fair errors slightly optimistic" is not supported; fair model barely beats persistence | Previous-hour litres: 42.4 kW, +6.6 %; persistence 47.1 kW |
| 7 | Low | Fair test §6; assumptions | The 9.7 % rests on an unregistered assumption (return moves with the setpoint at equal load) | Supply shift +1.02 °C; ΔT at zero plate load 0.68 vs 0.80 K |
| 8 | Low | Profile T3, K4 | No dose-response in T3 and not said; cold store bunches at 4.4 °C, not discussed | 55.1 % vs 43.5 % above 4 °C; 713 h at exactly 4.4 °C |
| 9 | Low | Profile step 2; fair test §5 | "Return only known after the hour" overstated (only the shifted value is future); datasheet sensitivity is for *supply*, compared with a *return* coefficient | — |
| 10 | Low | `shore-fair-test.py` | Loading the pilot wrote `__pycache__` into `data/` | — |
| 11 | Nit | `shore-clean.py`; tests | CSV rounding loses ~19 L of 24 million; no test that the test period is before 20 Jul and after training | — |

Also noted for later: the energy engineer's meter EM-01 includes the pumps (44 kW rated), unlike M4 → carried into Deep water.

### Verified correct (reviewer)

- Clean rebuild with `make all`; 20 tests pass; deterministic outputs.
- DST: `t` = UTC+1 for all 34,921 rows; repeated hour in file order; skipped hour not invented.
- No lost rows (34,921 / 8,736 / 1,623) or energy (M4 627,801 kWh); site and filling totals exact.
- Stuck window exact (491 h); flags correct; `after_change` from 20 Jul 06:00.
- Pilot reproduced exactly; by-date split clean; hour-ahead inputs all known at the start of the hour.
- Fair-test numbers and the 30.4 % → 9.7 % diagnostic reproduced; T2 and T4 numbers reproduced.

## What was done with it

The owner approved all 11 fixes. Each is listed with what changed, in commit `0e20362` on the `shore` branch. After the fixes: `make all` passes 22 tests.

| # | Fix |
|---|---|
| 1 | Cold-store heat counts only 330 ml glass and 330 ml can; A6 corrected; all physics heat figures regenerated |
| 2 | K2 note rewritten; weekly mix table added as evidence |
| 3 | T4 now gives a day-bootstrap 95 % range and the regression estimate, and says whether it can be told from 0 |
| 4 | K3 names both the setpoint and the valve repair |
| 5 | Fair test §6 adds production load rows and names it as a second explanation |
| 6 | Fair test adds a persistence baseline and a previous-hour-litres variant; A13 corrected |
| 7 | A15 registered (return moves with the setpoint at equal load), with the ΔT evidence in the fair test |
| 8 | T3 says there is no dose-response and adds a time-of-day check; K4 notes the 4.4 °C bunching |
| 9 | Wording corrected in profile step 2 and fair test §5 |
| 10 | Pilot is loaded without writing bytecode; a test checks `data/` stays clean |
| 11 | CSV precision raised; tests check that testing is after training and before 20 Jul 06:00 |
