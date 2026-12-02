#!/bin/sh
# Start Portfolio X-Ray.
#   ./start.sh [statements-folder] [data-folder]
# Statements go in <statements-folder>/inbox (default ./statements). The data (database,
# settings, backups) is a folder on this machine too (default ./data); it is yours and owner-only.
# Open http://127.0.0.1:8501 afterwards. Files the app writes belong to you, not to root.
set -eu
STATEMENTS="${1:-./statements}"
DATA="${2:-./data}"
mkdir -p "$STATEMENTS/inbox" "$STATEMENTS/processed" "$STATEMENTS/failed" "$DATA"
chmod 700 "$DATA"
PORTFOLIO_STATEMENTS="$(cd "$STATEMENTS" && pwd)"
PORTFOLIO_DATA="$(cd "$DATA" && pwd)"
PORTFOLIO_STATEMENTS_LABEL="$PORTFOLIO_STATEMENTS"
PORTFOLIO_UID="$(id -u)"
PORTFOLIO_GID="$(id -g)"
export PORTFOLIO_STATEMENTS PORTFOLIO_DATA PORTFOLIO_STATEMENTS_LABEL PORTFOLIO_UID PORTFOLIO_GID
docker compose up -d --build
echo "Portfolio X-Ray is starting: http://127.0.0.1:${PORTFOLIO_PORT:-8501}"
echo "Statements go in: $PORTFOLIO_STATEMENTS/inbox"
echo "Data is in:       $PORTFOLIO_DATA"
