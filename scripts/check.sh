#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python)}"
"$PYTHON_BIN" "$ROOT_DIR/scripts/check_supply_chain.py"
"$PYTHON_BIN" "$ROOT_DIR/scripts/check_guide.py"

cd "$ROOT_DIR/web"

npm ci --no-audit --no-fund
npm run build

if [ "${CI:-}" = "true" ] || [ -n "$(find "${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}" -maxdepth 2 -name "chromium*" 2>/dev/null | head -n 1)" ]; then
  npm run test:viewport
else
  echo "Skipping Playwright viewport tests (chromium not installed locally; run 'cd web && npm run test:viewport:install' to enable)."
fi

echo "CHECK OK"
