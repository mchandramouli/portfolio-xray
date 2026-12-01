#!/bin/sh
# Start Portfolio X-Ray.
#   ./start.sh [statements-folder] [--data-folder DIR]
# Statements go in <statements-folder>/inbox (default ./statements). The data lives in a Docker
# volume unless --data-folder is given. Open http://127.0.0.1:8501 afterwards.
# Files the app moves in your statements folder belong to you, not to root.
set -eu
STATEMENTS="./statements"
DATA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --data-folder) DATA="${2:?--data-folder needs a folder}"; shift 2 ;;
    *) STATEMENTS="$1"; shift ;;
  esac
done
mkdir -p "$STATEMENTS/inbox" "$STATEMENTS/processed" "$STATEMENTS/failed"
PORTFOLIO_STATEMENTS="$(cd "$STATEMENTS" && pwd)"
PORTFOLIO_UID="$(id -u)"
PORTFOLIO_GID="$(id -g)"
export PORTFOLIO_STATEMENTS PORTFOLIO_UID PORTFOLIO_GID
FILES="-f compose.yaml"
if [ -n "$DATA" ]; then
  mkdir -p "$DATA"
  chmod 700 "$DATA"
  PORTFOLIO_DATA="$(cd "$DATA" && pwd)"
  export PORTFOLIO_DATA
  FILES="$FILES -f compose.bind-data.yaml"
fi
# shellcheck disable=SC2086
docker compose $FILES up -d --build
echo "Portfolio X-Ray is starting: http://127.0.0.1:${PORTFOLIO_PORT:-8501}"
echo "Statements go in: $PORTFOLIO_STATEMENTS/inbox"
