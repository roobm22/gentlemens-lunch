#!/usr/bin/env bash
# Release checks shared by local maintainers and the Pages workflow (GL-10).
# Run after `python scripts/build.py`; exits non-zero before anything is committed or deployed.
# Prints no prediction values.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== Portable scoring regression tests"
python3 - <<'PY'
import pathlib, sys
from runpy import run_path
sys.path.insert(0, str(pathlib.Path("scripts").resolve()))
tests = run_path("scripts/tests/test_scoring.py")  # the GL25 workbook check skips without openpyxl
for name, check in tests.items():
    if name.startswith("test_"):
        check()
        print("ok", name)
PY

echo "== Frozen GL26 award baseline (208 awards, totals, ranks, title; approved 2026-12-12)"
python3 -m unittest discover -s scripts/tests -p "test_gl26_baseline.py"

echo "== Scoring integrity (units, cancellations, aliases, review flags)"
python3 -m unittest discover -s scripts/tests -p "test_scoring_integrity.py"

echo "== Input data contract (season, picks, results, history, generated JSON)"
python3 scripts/validate_inputs.py
python3 -m unittest discover -s scripts/tests -p "test_validate_inputs.py"

echo "== Publication gate, rule drift and synthetic reveal rehearsal"
python3 -m unittest discover -s scripts/tests -p "test_publication_gate.py"

echo "== Hidden answers do not change public output (two synthetic answer sets)"
python3 -m unittest discover -s scripts/tests -p "test_hidden_answer_equivalence.py"

echo "== Market refresh retention and asset versioning"
python3 -m unittest discover -s scripts/tests -p "test_market_refresh.py"
python3 -m unittest discover -s scripts/tests -p "test_asset_stamping.py"

echo "== Deterministic site build"
python3 -m unittest discover -s scripts/tests -p "test_deterministic_build.py"

echo "== Data source registry and observation model"
python3 scripts/sources.py --check
python3 -m unittest discover -s scripts/tests -p "test_sources.py"
python3 -m unittest discover -s scripts/tests -p "test_market_freshness.py"
python3 -m unittest discover -s scripts/tests -p "test_market_data.py"
python3 -m unittest discover -s scripts/tests -p "test_refresh_workflow.py"

echo "== Expected points (offline, synthetic) and read-only Kalshi integration"
python3 scripts/market_map.py --check
for suite in probabilities market_map expected_points projection_publication kalshi_disabled fetch_probabilities; do
  python3 -m unittest discover -s scripts/tests -p "test_${suite}.py"
done

echo "== Event calendar and candidate results (offline, synthetic)"
python3 scripts/sports_results.py --check
python3 -m unittest discover -s scripts/tests -p "test_sports_results.py"

echo "== Certification, result proposals, monitoring and workflow safety (offline, synthetic)"
python3 scripts/certification.py --check
for suite in certification propose_results ops_status workflow_safety; do
  python3 -m unittest discover -s scripts/tests -p "test_${suite}.py"
done

echo "== Rule amendment change records and intake freeze (offline)"
python3 scripts/rule_config.py --check
python3 -m unittest discover -s scripts/tests -p "test_rule_amendments.py"

echo "== Post-reveal pick corrections and D1 re-export protection (offline)"
python3 scripts/pick_corrections.py --check
python3 -m unittest discover -s scripts/tests -p "test_pick_corrections.py"

echo "== Season update emails: schedule, content, commentary guard, send gates (offline)"
python3 -m unittest discover -s scripts/tests -p "test_email_updates.py"

echo "== Phase 6 end to end: one synthetic season through the whole chain"
python3 -m unittest discover -s scripts/tests -p "test_phase6_integration.py"

echo "== Backups, snapshots and privacy guards"
python3 -m unittest discover -s scripts/tests -p "test_backups_*.py"

echo "== Complete Pages artifact"
python3 scripts/check_publication.py
