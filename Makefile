# One command per stage. Run from the repo root. `make all` reruns everything from the raw data.
PY ?= python3

.PHONY: all profile shore-clean shore-fair-test test
all: profile shore-clean shore-fair-test test

profile:        ## Shore step 2: profile the raw data -> work/shore-profile.md
	$(PY) work/shore-profile.py

shore-clean:    ## Shore step 3: clean tables + work/shore-data-log.md
	$(PY) work/shore-clean.py

shore-fair-test: ## Shore steps 4-5: reproduce the pilot, fair test -> work/shore-fair-test.md
	$(PY) work/shore-fair-test.py

test:
	$(PY) -m pytest -q
