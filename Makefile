# One command per job. `make all` regenerates the data and reruns every check.
PY := .venv/bin/python

.PHONY: all setup data test redteam h1

all: data test

setup:            ## create the virtual environment and install the solver
	python3 -m venv .venv
	$(PY) -m pip install -r requirements.txt

data:             ## regenerate data/v1 (byte-identical for the same seed and config)
	$(PY) -m generator.cli --out data/v1

test:             ## simulator tests, hand-built gate cases, both differential tests
	$(PY) experiments/m2_checks.py

redteam:          ## re-plant errors with the isolated planter's script and score each library level
	$(PY) tests/redteam/plant.py
	$(PY) tests/redteam_run.py --level brief
	$(PY) tests/redteam_run.py --level curated
	$(PY) tests/redteam_run.py --level exact --show-misses

h1:               ## re-score H1 and H2 from the saved model-written modules (no model calls, no cost)
	$(PY) experiments/h1_tasks.py --partition test
	$(PY) experiments/h1_evaluate.py --partition test
	$(PY) experiments/h1_report.py
	$(PY) experiments/h1_analysis.py
