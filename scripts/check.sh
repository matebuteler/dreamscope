#!/usr/bin/env bash
# Run every check: daemon tests, plugin validation, mod tests, and (if a tsc is
# available) a type-check of the mod. Usage: scripts/check.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

echo "== daemon tests"
(cd daemon && "$root/.venv/bin/python" -m pytest -q)

echo "== plugin validate"
claude plugin validate . | grep -E "Validation (passed|failed)"

echo "== mod tests"
claude plugin test . | tail -3

# TSC: a tsc command line, e.g. "npx tsc" or "node /path/to/typescript/bin/tsc".
if [[ -n "${TSC:-}" ]]; then
  echo "== mod type-check"
  types=".claude-plugin/types"
  if [[ ! -d "$types/claude-code" ]]; then
    echo "(skipped: $types is written by Claude Code once the mod has loaded)"
  else
    $TSC -p tsconfig.json && echo "types ok"
  fi
fi
