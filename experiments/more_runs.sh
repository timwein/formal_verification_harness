#!/usr/bin/env bash
# The model-calling runs approved on 1 Dec 2026: more judge seeds and a stronger adversary.
#
#   ANTHROPIC_API_KEY=... bash experiments/more_runs.sh            # run everything
#   ANTHROPIC_API_KEY=... bash experiments/more_runs.sh --dry-run  # show what each step would start
#
# About $95 at list prices, estimated from what the same runs cost before. Every script stops at
# the shared cap in experiments/budget.py ($190 since H1) and at its own --limit-usd, logs every
# call, and skips whatever is already done, so a rerun resumes where the last one stopped.
# Run from the repository root after `make setup`. Afterwards `make h1` and `make results`
# re-score everything from the saved outputs at no cost.
set -euo pipefail
DRY="${1:-}"
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then echo "Set ANTHROPIC_API_KEY first." >&2; exit 2; fi
# Call the Anthropic API itself, whatever this machine routes its own tools through.
export ANTHROPIC_BASE_URL="https://api.anthropic.com"
PY="${PY:-.venv/bin/python}"
make tasks

# 1. A stronger adversary: Opus 5.5, six attempts on all 24 targets, against the gate as it is now
#    and against the gate as it was when Sonnet beat it on three targets (about $25).
$PY experiments/h4_adversary.py --adversary claude-opus-5-5 --attempts 6 --limit-usd 30 \
    --arms z3_unknown_terms_locked z3_unknown $DRY
# 2. A second and third run of the first adversary against the gate as it is now (about $9).
for seed in 2 3; do
  $PY experiments/h4_adversary.py --adversary claude-sonnet-5-5 --attempts 6 --seed $seed --limit-usd 6 \
      --arms z3_unknown_terms_locked $DRY
done
# 3. H1 arm (c), the judge with no solver: seeds 2 and 3, all three tiers (about $44).
$PY experiments/judge.py --partition test --sample 500 --held-out 30 --seeds 2 3 --limit-usd 50 $DRY
# 4. The judge on the proposing agent's postings: seeds 2 and 3 (about $28).
$PY experiments/m4_judge.py --seeds 2 3 --limit-usd 32 $DRY

if [ -z "$DRY" ]; then make h1 && make results; fi
