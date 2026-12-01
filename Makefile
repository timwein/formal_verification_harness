# One command per job. `make all` regenerates the data and reruns every check.
PY := .venv/bin/python

.PHONY: all setup data test redteam tasks h1 results f1 ui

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

tasks:            ## rebuild the per-contract task files the later steps read (not stored in git; a few seconds)
	$(PY) experiments/h1_tasks.py --partition dev
	$(PY) experiments/h1_tasks.py --partition test

h1: tasks         ## re-score H1 and H2 from the saved model-written modules (no model calls, no cost)
	$(PY) experiments/h1_evaluate.py --partition test
	$(PY) experiments/h1_report.py
	$(PY) experiments/h1_analysis.py
	python3 experiments/h1_charts.py

results: tasks    ## re-score everything after H1 from the saved model outputs (no model calls, no cost)
	$(PY) experiments/m3_evaluate.py
	$(PY) experiments/m4_score.py --partition test
	$(PY) experiments/h3_growth.py
	python3 experiments/h4_adversary.py --replay
	python3 experiments/h4_score.py
	python3 experiments/h5_downside.py
	python3 experiments/cost_log.py
	$(PY) experiments/f1_checks.py --show 0
	$(PY) ui/build_data.py

f1:               ## score the four no-model checks on correct readings and planted misreadings (no cost, about two minutes)
	$(PY) experiments/f1_checks.py

ui:               ## rebuild the demo page's data, then serve the page and the gate behind its workbench at http://localhost:8765
	$(PY) ui/build_data.py
	$(PY) ui/serve.py --port 8765
