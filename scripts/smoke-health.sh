#!/usr/bin/env bash
# Smoke health probes against a running muRooDio host.
# Usage: ./scripts/smoke-health.sh <host>
set -euo pipefail

HOST="${1:-127.0.0.1}"
fail=0

probe() {
  local name="$1" url="$2" expect="$3"
  echo "==> $name  $url"
  body="$(curl -fsS --max-time 10 "$url" || true)"
  if [[ -z "$body" ]]; then
    echo "FAIL: empty/unreachable"
    fail=1
    return
  fi
  echo "$body"
  if [[ -n "$expect" && "$body" != *"$expect"* ]]; then
    echo "FAIL: expected substring: $expect"
    fail=1
  else
    echo "OK"
  fi
}

probe "ingest live"  "http://${HOST}:8092/health/live"  '"status":"ok"'
probe "ingest ready" "http://${HOST}:8092/health/ready" '"yt_dlp":true'
probe "radio live"   "http://${HOST}:8091/health/live"  '"status":"ok"'
probe "radio ready"  "http://${HOST}:8091/health/ready" '"status":"ok"'
probe "navidrome"    "http://${HOST}:4533/ping"         "pong"

echo "==> snapweb http://${HOST}:1780/ (informational)"
code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "http://${HOST}:1780/" || echo 000)"
echo "HTTP $code"

echo "==> icecast radio stream http://${HOST}:8001/radio (informational)"
code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 "http://${HOST}:8001/radio" || echo 000)"
echo "HTTP $code"

if [[ "$fail" -ne 0 ]]; then
  echo "SMOKE FAILED"
  exit 1
fi
echo "SMOKE PASSED (ingest + radio + navidrome). Verify AirPlay/Spotify and live DJ Harbor input separately."
