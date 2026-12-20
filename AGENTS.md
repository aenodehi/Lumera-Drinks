# AGENTS.md — instructions for any AI tool working in this repo

## Project
CoverTech hiring take-home, **Applied Scientist** seat, Lumera Drinks case (a malt-drink plant).
Question behind everything: *does the physics agree with the data?* Brief: `01-your-brief.pdf`.
**Confidential:** never publish this repo or its contents. The repo must stay private.

## Depths (stages) and their deliverables
1. **Shore**: clean the data and test the pilot model fairly → `work/shore-*`
2. **Shallows**: physics model of chiller meter M4 + one-day plan formulation → `work/shallows-*`
3. **Deep water**: check the claimed saving after 20 Jul 2026 → `work/deep-*`
4. **Open sea**: predict and optimise Thu 27 Aug 2026 → `work/open-*`
5. **Come ashore**: `hand-over/`, `owner-note.md` (≤200 words, plain), `ai-record/`, `your-ideas.md`, `README.md`

## How we work (gates)
- Plan first, then the owner (Farhad) approves, then implement. **Build only what was approved**; ask before
  touching anything outside the agreed scope.
- One branch and one pull request per stage (`shore`, `shallows`, `deep`, `open`).
- Tests come before analysis. Every number in a report must come from code in `work/`.
- Every data change is logged (date range, what, why) in `work/shore-data-log.md`.
- Assumptions are written down as they are made, with a reason.
- Prefer honest ranges and refusals over impressive numbers.

## Conventions
- Python 3.11+, pandas/numpy/scipy/scikit-learn; solver: HiGHS (via scipy or highspy).
- File names in `work/`: depth first, lower case, hyphens, e.g. `shore-clean.py`.
- Units in variable names: `_kw`, `_kwh`, `_c`, `_l`, `_kj`.
- Never edit `data/`. Read raw files, write outputs to `work/`.
- Fixed random seeds. `make all` must rerun everything from raw data.

## Facts worth knowing (from `data/`)
- Plant clock; DST forward 29 Mar 2026, back 25 Oct 2026. Plant closed on Sundays.
- M4 = chillers only (kW, 15-min average starting at the timestamp). EM-01 (whole plant, includes pumps) is NOT in the files.
- Chillers: 2 × 340 kW cooling at 15 °C outdoor air (−1 %/°C above 15 °C); 135 kW is the *electrical* input each.
- About +3 % chiller electricity per 1 °C colder leaving glycol (datasheet).
- Glycol setpoint −2.0 → −1.0 °C and bypass valve repair on Mon 20 Jul 2026 06:00.
- Chiller fault in the week of 9 Nov 2026.
- Big customer moved glass → PET in Sep 2026 (PET is cooled only to 18 °C).
