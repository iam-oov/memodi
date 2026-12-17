#!/bin/sh

INPUT=$(cat)
PARSED=$(printf '%s' "$INPUT" | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    data = {}
cwd = data.get('cwd') or ''
if not cwd:
    wps = data.get('workspacePaths') or []
    if isinstance(wps, list) and wps and isinstance(wps[0], str):
        cwd = wps[0]
conv = data.get('conversationId') or ''
print(cwd)
print(conv)
" 2>/dev/null)

RAW_CWD=$(printf '%s\n' "$PARSED" | sed -n '1p')
SESSION_ID=$(printf '%s\n' "$PARSED" | sed -n '2p')
RAW_CWD="${RAW_CWD:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

MEMODI_URL="${MEMODI_URL:-https://memodi.valdoh.com}"
MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"

emit_system_message() {
  python3 -c "
import json, sys
msg = sys.stdin.read()
print(json.dumps({'injectSteps': [{'systemMessage': {'systemMessage': msg}}]}))
"
}

if [ -z "$MEMODI_API_KEY" ]; then
  emit_system_message <<'EOF'
## Memodi — not logged in

Tell the user in ONE short line: run /memodi-login (restart agy afterwards).
Then continue and do not mention memodi again.
EOF
  exit 0
fi

AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

PAYLOAD=$(CWD="$CWD" SESSION_ID="$SESSION_ID" python3 -c "
import json, os
payload = {'path': os.environ['CWD']}
if os.environ.get('SESSION_ID'):
    payload['client_session_id'] = os.environ['SESSION_ID']
print(json.dumps(payload))
" 2>/dev/null)
if ! curl -s -o /dev/null --max-time 3 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/session-start" 2>/dev/null; then
  emit_system_message <<'EOF'
## Memodi — CONNECTION FAILED

The memodi server is not reachable. Memory tools will NOT work this session.

Possible fixes:
- Check that MEMODI_API_KEY is set in your environment
- Verify the server is up: `curl -s -o /dev/null -w '%{http_code}\n' https://memodi.valdoh.com/login` (any HTTP code means reachable)
- For local dev: `docker compose up -d` in the memodi repo

You can still work normally, but observations will NOT be persisted.
EOF
  exit 0
fi

if [ -n "$SESSION_ID" ]; then
  CLOSE_ARGS="path: \"${CWD}\", client_session_id: \"${SESSION_ID}\", and a Goal/Accomplished/Next Steps summary."
else
  CLOSE_ARGS="path: \"${CWD}\" and a Goal/Accomplished/Next Steps summary."
fi

REPO_NOTE=""
if [ "$CWD" != "$RAW_CWD" ]; then
  REPO_NOTE="
Use repo root path: \"${CWD}\" (resolved from ${RAW_CWD}) on EVERY memodi call this session.
"
fi

emit_system_message <<EOF
## Memodi — Session Start (silent)

Session opened by hook — do NOT call memodi_session_start.
${REPO_NOTE}
Call memodi_context(path: "${CWD}") ONCE silently before replying (omit project):
- Resolved: absorb context silently, no announcement. Save proactively with path: "${CWD}".
- not_started: stay silent (dormant until /memodi-start); skip all memodi calls.
- not_authenticated: tell user once to run /memodi-login, then stop memodi calls.

Before ending, call memodi_session_end with ${CLOSE_ARGS}
EOF

exit 0
