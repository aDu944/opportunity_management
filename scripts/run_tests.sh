#!/usr/bin/env bash
# Runs every test that works without a Frappe site, plus a scan for code that
# cannot run (syntax errors, undefined names, duplicate definitions).
#
#   pip install pytest ruff && scripts/run_tests.sh
#
# Each file gets its own process: many install a fake `frappe` in
# sys.modules, which would leak into the next file.
set -uo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=. PY="${PYTHON:-python3}"
TESTS=opportunity_management/opportunity_management/tests

"$PY" -m ruff check --no-cache --target-version py312 \
  --select E9,F63,F7,F82,F811 opportunity_management
lint=$?

# These two need a bench: `bench --site <site> run-tests`.
find "$TESTS" -name 'test_*.py' \
  ! -name test_whatsapp_webhook.py ! -name test_whatsapp_conversation.py -print0 |
  sort -z | xargs -0 -P 4 -n 1 bash -c '
    out=$("$PY" -m pytest -q -p no:cacheprovider "$0" 2>&1); code=$?
    if [ $code -ne 0 ]; then echo "FAIL $0"; echo "$out"; exit 1; fi
    echo "ok   $(basename "$0"): $(echo "$out" | tail -1)"'
tests=$?

[ $lint -eq 0 ] && [ $tests -eq 0 ] && echo "All checks passed."
