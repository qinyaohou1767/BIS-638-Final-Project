#!/bin/sh
# Regenerate the analysis tables, checks, and figures from saved local exports.
# Stop at the first failed stage so later scripts do not read stale outputs.
set -eu

# Resolve input and output paths relative to this script.
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$#" -ne 0 ]; then
    printf '%s\n' "Usage: sh run_audit.sh" >&2
    exit 2
fi

# Prefer the local environment, with an explicit interpreter override for other setups.
TASK_PYTHON="$TASK_ROOT/.venv-local/bin/python"
if [ ! -x "$TASK_PYTHON" ]; then
    TASK_PYTHON="$TASK_ROOT/.venv/bin/python"
fi
TASK_PYTHON="${CBB6380_PYTHON:-$TASK_PYTHON}"
if ! command -v "$TASK_PYTHON" >/dev/null 2>&1; then
    printf '%s\n' "Python is unavailable at $TASK_PYTHON. Set CBB6380_PYTHON to a working Python 3.12 environment. See README.md." >&2
    exit 1
fi
# Check for the saved BigQuery totals before the analysis rewrites local outputs.
if [ ! -f "$TASK_ROOT/audit/independent_source_audit.csv" ]; then
    printf '%s\n' "The saved independent source audit CSV is required at audit/independent_source_audit.csv." >&2
    exit 1
fi

# Use a writable figure cache and consistent Python hashing across stages.
export MPLCONFIGDIR="${MPLCONFIGDIR:-${TMPDIR:-/tmp}/cbb6380-mpl}"
export PYTHONHASHSEED=0
export PYTHONDONTWRITEBYTECODE=1
# Build A0 and the sensitivity cohorts first. The audits and figures read
# those cohorts and the summaries written by the analysis scripts.
"$TASK_PYTHON" "$TASK_ROOT/analyze.py"
"$TASK_PYTHON" "$TASK_ROOT/analyze_sensitivity.py"
"$TASK_PYTHON" "$TASK_ROOT/verify_results.py"
"$TASK_PYTHON" "$TASK_ROOT/audit_experiments.py"
"$TASK_PYTHON" "$TASK_ROOT/followup_models.py"
"$TASK_PYTHON" "$TASK_ROOT/build_audit_figures.py"
