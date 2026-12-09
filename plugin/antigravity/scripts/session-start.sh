#!/bin/sh
# Memodi — Antigravity SessionStart hook
#
# 1. Reads cwd (or workspacePaths[0]) + conversationId from stdin JSON
# 2. Checks if memodi server is reachable
# 3. Emits strict protojson injectSteps with the silent context-loading protocol
# 4. Opens the memodi session over plain HTTP (/hooks/session-start),
#    tagged with this conversationId — deterministic, does not depend on
#    the model remembering to call memodi_session_start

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

# --- Check connectivity ---
if ! curl -s -o /dev/null --max-time 2 $AUTH_HEADERS "${MEMODI_URL}/mcp" 2>/dev/null; then
  emit_system_message <<'EOF'
## Memodi — CONNECTION FAILED

The memodi server is not reachable. Memory tools will NOT work this session.

Possible fixes:
- Check that MEMODI_API_KEY is set in your environment
- Verify the server is up: `curl -s -o /dev/null -w '%{http_code}\n' https://memodi.valdoh.com/mcp` (any HTTP code means reachable)
- For local dev: `docker compose up -d` in the memodi repo

You can still work normally, but observations will NOT be persisted.
EOF
  exit 0
fi

# --- Session-close arguments ---
if [ -n "$SESSION_ID" ]; then
  CLOSE_ARGS="path: \"${CWD}\", client_session_id: \"${SESSION_ID}\", and a
structured summary (Goal / Accomplished / Next Steps). Passing
client_session_id targets THIS conversation's own session — concurrent
sessions in the same folder each have their own, and leaving it out risks
closing another session's."
else
  CLOSE_ARGS="path: \"${CWD}\" and a structured summary (Goal / Accomplished
/ Next Steps)."
fi

REPO_NOTE=""
if [ "$CWD" != "$RAW_CWD" ]; then
  REPO_NOTE="
Your folder (${RAW_CWD}) belongs to the repo at ${CWD}. Use path: \"${CWD}\"
on EVERY memodi call this session, never the folder itself.
"
fi

# --- Emit context-loading protocol BEFORE the session-start POST ---
emit_system_message <<EOF
## Memodi Memory — Session Start (resolve silently)

This hook manages the memodi session for this workspace — do NOT call
memodi_session_start yourself. Resolve context ONCE this session, before
responding. Do this SILENTLY — no status line, no announcement, no mention
of memodi.
${REPO_NOTE}
1. Call memodi_context with path: "${CWD}" — do NOT pass project; let
   memodi derive it from path.

   - Resolved (returns observations / last_session): the workspace is
     registered here. Read the last session summary and the returned
     observations for context. Carry the context into your work — do NOT
     print or narrate any of this.

   - {"type": "not_started"}: this path is NOT registered on this machine.
     Do NOTHING and say NOTHING. Do not warn, do not suggest a command, do
     not mention memodi at all. Memory stays dormant until the user runs
     /memodi-start. Never re-check this during the session.

   - {"type": "not_authenticated"}: the api key is missing or invalid.
     State this in ONE short line, then continue without memory. Do not
     repeat it on later calls.

PROACTIVE SAVE (only if the workspace resolved): after any decision, bug
fix, discovery, convention, or user confirmation, call memodi_save
(path: "${CWD}") immediately — no announcement needed. If not_started,
skip saves silently.

SESSION CLOSE (only if the workspace resolved): before the conversation
ends, call memodi_session_end with ${CLOSE_ARGS} Calling memodi_session_end
yourself (or the user running /memodi-end) is how the next session gets a
real recap.
EOF

# --- Open the session over plain HTTP (opt-in inert: not_started/not_authenticated are no-ops) ---
PAYLOAD=$(CWD="$CWD" SESSION_ID="$SESSION_ID" python3 -c "
import json, os
payload = {'path': os.environ['CWD']}
if os.environ.get('SESSION_ID'):
    payload['client_session_id'] = os.environ['SESSION_ID']
print(json.dumps(payload))
" 2>/dev/null)
curl -s -o /dev/null --max-time 5 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/session-start" 2>/dev/null || true

exit 0
