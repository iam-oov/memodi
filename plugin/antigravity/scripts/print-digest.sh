#!/bin/sh
# Memodi — Terminal startup digest printer for Antigravity CLI (agy)
#
# Fetches a preformatted recap of open todos and last session pending items
# from /hooks/digest and prints it to the terminal right before interactive
# `agy` launches (matching Claude Code's SessionStart digest banner).
# Silent on every failure — no api key, unreachable server, unregistered path,
# or empty digest never adds noise or blocks startup.

[ -z "$MEMODI_API_KEY" ] && exit 0

RAW_CWD="${1:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

MEMODI_URL="${MEMODI_URL:-https://memodi.valdoh.com}"
MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"

AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

PAYLOAD=$(CWD="$CWD" python3 -c "
import json, os
print(json.dumps({'path': os.environ['CWD']}))
" 2>/dev/null)
[ -z "$PAYLOAD" ] && exit 0

RESPONSE=$(curl -s --max-time 2 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/digest" 2>/dev/null)
[ -z "$RESPONSE" ] && exit 0

printf '%s' "$RESPONSE" | python3 -c "
import json, sys
try:
    digest = json.load(sys.stdin).get('digest', '')
except Exception:
    digest = ''
if isinstance(digest, str) and digest.strip():
    print(digest.rstrip())
    print()
" 2>/dev/null

exit 0
