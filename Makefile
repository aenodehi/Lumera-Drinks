# One command per stage. Run from the repo root. `make all` reruns everything from the raw data.
PY ?= python3

.PHONY: all profile shore-clean shore-fair-test shallows-energy shallows-a7 shallows-m4 test
all: profile shore-clean shore-fair-test shallows-energy shallows-a7 shallows-m4 test

profile:        ## Shore step 2: profile the raw data -> work/shore-profile.md
	$(PY) work/shore-profile.py

shore-clean:    ## Shore step 3: clean tables + work/shore-data-log.md
	$(PY) work/shore-clean.py

shore-fair-test: ## Shore steps 4-5: reproduce the pilot, fair test -> work/shore-fair-test.md
	$(PY) work/shore-fair-test.py

shallows-energy: ## Shallows step 1: thermal energy balance -> work/shallows-energy-balance.md
	$(PY) work/shallows-energy-balance.py

shallows-a7:     ## Shallows step 2: A7 bypass / flow investigation -> work/shallows-a7.md
	$(PY) work/shallows-a7.py

shallows-m4:     ## Shallows step 3: M4 physics model (pre-registered plan) -> work/shallows-m4-model.md
	$(PY) work/shallows-m4-model.py

test:
	$(PY) -m pytest -q
