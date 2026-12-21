#!/usr/bin/env bash
# Smoke test of the image, run with the same limits as the demo server: non-root, read-only root file system,
# /tmp as a small tmpfs, all capabilities dropped, 512 MB of memory. Checks health and one full flow:
# compare -> review -> checklist with the verdict, plus a hostile upload refused with 422.
# Usage: scripts/smoke_container.sh [image]   (default plclens:smoke)
set -euo pipefail
IMG="${1:-plclens:smoke}"
NAME="plclens-smoke-$$"
PORT="${PORT:-18077}"
BASE="http://127.0.0.1:${PORT}"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; docker logs "$NAME" 2>&1 | tail -20 >&2; exit 1; }

docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:8077" \
  --read-only --tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges \
  --memory 512m --pids-limit 128 "$IMG" >/dev/null

for _ in $(seq 1 60); do curl -fsS "$BASE/healthz" >/dev/null 2>&1 && break; sleep 0.5; done
[ "$(curl -fsS "$BASE/healthz")" = '{"status":"ok"}' ] || fail "health"
echo "ok   health"

[ "$(docker exec "$NAME" id -u)" != "0" ] || fail "runs as root"
docker exec "$NAME" sh -c 'touch /app/x' 2>/dev/null && fail "root file system is writable"
echo "ok   non-root, read-only root file system"

Q="project=pump_station&old=v1&new=v5"
page="$(curl -fsS "$BASE/compare?$Q")"
echo "$page" | grep -q 'data-sev="critical"' || fail "compare page has no critical change"
id="$(echo "$page" | grep -o 'name="change_id" value="[^"]*"' | head -1 | sed 's/.*value="//;s/"$//')"
[ -n "$id" ] || fail "no change id on the page"
echo "ok   compare ($(echo "$page" | grep -c '<article class="change') changes)"

code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/review" \
  --data-urlencode "pair=pump_station:v1->v5" --data-urlencode "change_id=$id" \
  --data-urlencode "verdict=confirmed" --data-urlencode "who=smoke" --data-urlencode "note=checked in the container" \
  --data-urlencode "back=/compare?$Q")"
[ "$code" = "303" ] || fail "review returned $code"
curl -fsS "$BASE/checklist?$Q&fmt=md" | grep -q 'review: confirmed by smoke' || fail "verdict not in the checklist"
echo "ok   review saved and exported in the checklist"

tmp="$(mktemp -d)"
printf '%s' '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]><project>&x;</project>' > "$tmp/evil.xml"
code="$(curl -s -o /dev/null -w '%{http_code}' -F "old=@$tmp/evil.xml" -F "new=@$tmp/evil.xml" "$BASE/upload")"
rm -rf "$tmp"
[ "$code" = "422" ] || fail "hostile upload returned $code"
echo "ok   hostile upload refused (422)"

mem="$(docker stats --no-stream --format '{{.MemUsage}}' "$NAME")"
echo "ok   memory in use: $mem"
echo "PASS"
