#!/bin/bash

set -euo pipefail

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-5000}"
WORKERS="${WORKERS:-2}"

TOTAL_START=$(date +%s)
echo "[$(date '+%Y-%m-%d %H:%M:%S')] arxiv-sanity-lite"
echo "========================================"

# --- Step 1: Fetch new papers ---
echo "[1/3] Fetching papers from arxiv API..."
T0=$(date +%s)

set +e
uv run arxiv_daemon.py --num 2000
FETCH_EXIT=$?
set -e

echo "[1/3] Done ($(( $(date +%s) - T0 ))s)"
echo "----------------------------------------"

# --- Step 2: Recompute features if new papers arrived ---
if [ $FETCH_EXIT -eq 0 ]; then
    echo "[2/3] New papers detected — recomputing tfidf features..."
    T0=$(date +%s)
    uv run compute.py
    echo "[2/3] Done — features saved to data/features.p ($(( $(date +%s) - T0 ))s)"
else
    echo "[2/3] No new papers — skipping feature recompute"
fi

echo "----------------------------------------"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Update complete ($(( $(date +%s) - TOTAL_START ))s)"
echo "========================================"

# --- Step 3: Start web server ---
echo "[3/3] Starting web server"
echo "  http://${HOST}:${PORT}  (workers: ${WORKERS})"
echo "========================================"

exec uv run gunicorn \
  --workers "${WORKERS}" \
  --bind "${HOST}:${PORT}" \
  --access-logfile - \
  serve:app
