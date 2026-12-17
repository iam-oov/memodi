#!/bin/sh

MEMODI_URL="${MEMODI_URL:-https://memodi.valdoh.com}"

[ -z "$MEMODI_API_KEY" ] && exit 0

INPUT=$(cat)
PROMPT=$(printf '%s' "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('prompt',''))" 2>/dev/null)
CWD=$(printf '%s' "$INPUT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('cwd',''))" 2>/dev/null)
SESSION_ID=$(printf '%s' "$INPUT" | python3 -c "import sys,json; v=json.load(sys.stdin).get('session_id',''); print(v if isinstance(v,str) else '')" 2>/dev/null)

[ -z "$PROMPT" ] && exit 0

RAW_CWD="${CWD:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

MAX_QUERY=2000
QUERY=$(printf '%s' "$PROMPT" | MAX_QUERY="$MAX_QUERY" python3 -c "
import os, sys
text = sys.stdin.read()
print(text[: int(os.environ['MAX_QUERY'])])
" 2>/dev/null)

MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"
AUTH_HEADERS=""
[ -n "$MEMODI_API_KEY" ] && AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

if ! curl -s -o /dev/null --max-time 2 $AUTH_HEADERS "${MEMODI_URL}/mcp" 2>/dev/null; then
  exit 0
fi

PAYLOAD=$(CWD="$CWD" QUERY="$QUERY" python3 -c "
import json, os
print(json.dumps({
    'path': os.environ['CWD'],
    'query': os.environ['QUERY'],
}))
" 2>/dev/null)
RESPONSE=$(curl -s --max-time 5 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/prompt-search" 2>/dev/null)

printf '%s' "$RESPONSE" | SESSION_ID="$SESSION_ID" python3 -c "
import hashlib, json, os, sys, tempfile

try:
    rows = json.load(sys.stdin)
except Exception:
    sys.exit(0)

if not isinstance(rows, list) or not rows:
    sys.exit(0)

session_id = os.environ.get('SESSION_ID', '').strip()
if session_id:
    digest = hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:16]
    seen_path = os.path.join(tempfile.gettempdir(), f'memodi-seen-{digest}.json')
    try:
        with open(seen_path, 'r', encoding='utf-8') as f:
            loaded = json.load(f)
        seen = {str(x) for x in loaded} if isinstance(loaded, list) else set()
    except Exception:
        seen = set()
    rows = [row for row in rows if str(row.get('id') or '') not in seen]
    if not rows:
        sys.exit(0)
    updated = sorted(seen | {str(row.get('id') or '') for row in rows if row.get('id')})
    try:
        fd = os.open(seen_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(updated, f)
    except Exception:
        pass

print('## Related memory (memodi — keyword match)')
print(
    'These prior observations may bear on the request. '
    'Call memodi_get_observation(id) before relying on any.'
)
for row in rows:
    topic_key = row.get('topic_key')
    if topic_key:
        tail = 'topic: ' + str(topic_key) + ' · project: ' + str(row.get('project'))
    else:
        tail = 'project: ' + str(row.get('project'))
    print(
        '- [' + str(row.get('type')) + '] ' + str(row.get('title'))
        + ' — ' + tail + ' (id: ' + str(row.get('id')) + ')'
    )
" 2>/dev/null

exit 0
