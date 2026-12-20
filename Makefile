# One command per stage. Run from the repo root.
PY ?= python3

.PHONY: all profile test
all: profile test

profile:        ## Shore step 2: profile the raw data -> work/shore-profile.md
	$(PY) work/shore-profile.py

test:
	$(PY) -m pytest -q
