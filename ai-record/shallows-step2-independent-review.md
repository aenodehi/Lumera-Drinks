# Independent review of Shallows step 2 (the A7 flow investigation)

**Date:** Tuesday 22 Dec 2026 · **Branch reviewed:** `shallows` at commit `875350f` · **Outcome:** all eleven findings fixed; verdict rule amended with the owner's choice of option (b)

## Who did it

- **Reviewer:** a separate Claude agent (general-purpose type, same model as the main assistant), started from the working session.
- **Independence:** no access to the working chat, its reasoning or expected results; only the repository, the brief and the data.
- **Tools:** shell and file reading on a **copy** of the repo (`/home/claude/review-a7`), its own scripts kept apart (`/home/claude/rv3`). It could not change the branch.
- **Requested by:** Farhad (owner): "verify Step 2 first", before step 3.
- **Duration:** about 4 minutes, 15 tool calls.

## What it was asked to do (summary of the brief)

Report only, no fixes. Check that `make all` rebuilds and `data/` is unchanged. Recompute independently the daily table (heat removed = load − tank storage change), the unmatched before/after table, the main regression effect and its week-block bootstrap range, the matched-cells effect, the 108 robustness cases, the idle-hours table and the proxy–mix correlations. Check physics and signs (storage sign; proxy change = exp(−δ) − 1; free slope vs slope 1; daily aggregation). Check that Q is independent of M4, including indirectly. Check that the verdict follows the rule and that the rule was fixed in advance, that "Inconclusive" is honest, and that the owner's six conditions are met. Find untested alternatives, untraceable numbers and weak tests.

## Final result (reviewer's verdict, condensed)

The arithmetic held: every output and every `data/` file byte-identical, all 77 tests passing, and every headline number reproduced exactly by independent code. "Inconclusive" was the honest label, but far less stable than reported, and two interpretations went beyond the evidence.

| # | Severity | Finding | Evidence (reviewer) |
|---|---|---|---|
| 1 | High | Verdict hinged on unexplained choices: slope-1 as main case gives Consistent; some bootstrap seeds give Not consistent; free slope β = 0.60, not 1 | Slope 1: −5.7 % (−10.6 to −0.5 %); 25 % of seeds put the lower bound ≥ −5.0 |
| 2 | Medium | Idle hours confounded by day type (76 % Sundays before, 42 % after) | Sundays 0.646 → 0.646 K; other days 0.535 → 0.670 K |
| 3 | Medium | Omitted base-load grid (0–40 kW) narrower than the data imply; effect shrinks as it grows | Idle ΔT × proxy ≈ 30–50 kW; wider grid: 78 % same sign |
| 4 | Medium | `data/README.txt` places the sensors at the chiller outlet and inlet; the report called the position unknown, and one table row contradicted it; the mixing mechanism was loose | README not cited |
| 5 | Medium | Mix correlation reading ignored flow that depends on which users run; thin mix overlap | r = +0.37 / +0.51; 16 days after 20 Jul below every day before (share ≤ 0.2) |
| 6 | Low | Q depends on M4 indirectly through step 1's cold-store delay; not disclosed | No delay: −0.8 % vs −1.3 %; label unchanged |
| 7 | Low | "Rule fixed before the results" not verifiable (same commit) | git log |
| 8 | Low | Operating hours not matched directly | — |
| 9 | Low | Some report facts typed (3 h, 105 m³/h, 60 m³, gap dates, grid values) | — |
| 10 | Low | Weak tests: no noise, no verdict-branch tests, M4 test cannot catch the M4-chosen delay | — |
| 11 | Nit | Storage taken first-to-last hour of a day (23 h); correction about 0.05 % of load, oversold | — |

**Verified correct (reviewer):** rebuild and `data/` unchanged; daily table (49/68 days, ΔT 1.925/1.653 K, Q 142.7/112.8 kW, proxy 66.7/58.5 kW/K); main effects (−1.26 %, −5.14 to +1.66 %; cells −5.25 %, −10.31 to −0.85 %); robustness (−8.20 to +0.65 %); idle table and mix correlations; storage sign; proxy formula; no dropped hours; verdict follows the coded rule; caveats and open questions present.

## What was done with it

The owner approved all eleven fixes and chose option (b) for the verdict rule.

| # | Fix |
|---|---|
| 1 | Four methods reported side by side with 2,000-draw week bootstraps and a five-seed sensitivity check; rule amended (b): a definite label only if all four methods give it; per-method rule unchanged. Result: Inconclusive under every method and every seed |
| 2 | Idle hours split by day type; Sundays show no change (0.646 → 0.646 K) |
| 3 | Base-load grid widened to 0–120 kW, UA to 0–2 kW/K; a linear model ΔT = (Q + B)/F fits the omitted load (about 63 kW); 768 robustness cases |
| 4 | Hydraulics section rewritten from `data/README.txt` (sensors at chiller outlet and inlet); contradicting row removed; question 1 to Imre narrowed to the bypass connections |
| 5 | Flow-by-users alternative listed; common-mix-range cases added to the robustness grid |
| 6 | Indirect M4 dependence disclosed; same-hour store heat added as a robustness variant (main free-slope change −0.8 %) |
| 7 | "Fixed before the results" removed; A35 marks the amendment as made after the review. From step 3 on, plans and rules are committed before running |
| 8 | Daily staffed hours added as a control |
| 9 | Delay, design flow, tank volume, gap dates and grid values read from results and constants |
| 10 | Tests added: noisy synthetic recovery for all four methods, offset recovery, every verdict-rule branch, the delay variant |
| 11 | Storage midnight to midnight; wording reduced to what it does (about 0.05 % of load) |
