#!/bin/sh

MEMODI_URL="${MEMODI_URL:-https://memodi.valdoh.com}"

if [ -z "$MEMODI_API_KEY" ]; then
  printf '{}\n'
  exit 0
fi

INPUT=$(cat)
PARSED=$(printf '%s' "$INPUT" | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    data = {}
inv = data.get('invocationNum', -1)
if inv != 0:
    sys.exit(0)
prompt = data.get('lastUserInput') or ''
if not isinstance(prompt, str) or not prompt.strip():
    sys.exit(0)
cwd = data.get('cwd') or ''
if not cwd:
    wps = data.get('workspacePaths') or []
    if isinstance(wps, list) and wps and isinstance(wps[0], str):
        cwd = wps[0]
conv = data.get('conversationId') or ''
if not isinstance(conv, str):
    conv = ''
print(json.dumps({'cwd': cwd, 'query': prompt[:2000], 'session_id': conv}))
" 2>/dev/null)

if [ -z "$PARSED" ]; then
  printf '{}\n'
  exit 0
fi

RAW_CWD=$(printf '%s' "$PARSED" | python3 -c "import json,sys; print(json.load(sys.stdin).get('cwd',''))" 2>/dev/null)
SESSION_ID=$(printf '%s' "$PARSED" | python3 -c "import json,sys; print(json.load(sys.stdin).get('session_id',''))" 2>/dev/null)
RAW_CWD="${RAW_CWD:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"
AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

PAYLOAD=$(CWD="$CWD" PARSED="$PARSED" python3 -c "
import json, os
data = json.loads(os.environ['PARSED'])
print(json.dumps({'path': os.environ['CWD'], 'query': data['query']}))
" 2>/dev/null)
if [ -z "$PAYLOAD" ]; then
  printf '{}\n'
  exit 0
fi

RESPONSE=$(curl -s --max-time 5 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/prompt-search" 2>/dev/null)

printf '%s' "$RESPONSE" | SESSION_ID="$SESSION_ID" python3 -c "
import hashlib, json, os, sys, tempfile

try:
    rows = json.load(sys.stdin)
except Exception:
    print('{}')
    sys.exit(0)

if not isinstance(rows, list) or not rows:
    print('{}')
    sys.exit(0)

session_id = os.environ.get('SESSION_ID', '').strip()
seen = set()
seen_path = None
if session_id:
    digest = hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:16]
    seen_path = os.path.join(tempfile.gettempdir(), f'memodi-seen-{digest}.json')
    try:
        with open(seen_path, 'r', encoding='utf-8') as f:
            loaded = json.load(f)
        if isinstance(loaded, list):
            seen = {str(x) for x in loaded}
    except Exception:
        seen = set()
    rows = [row for row in rows if str(row.get('id') or '') not in seen]
    if not rows:
        print('{}')
        sys.exit(0)
    updated = sorted(seen | {str(row.get('id') or '') for row in rows if row.get('id')})
    try:
        fd = os.open(seen_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(updated, f)
    except Exception:
        pass

lines = [
    '## Related memory (memodi — keyword match)',
    'These prior observations may bear on the request. '
    'Call memodi_get_observation(id) before relying on any.',
]
for row in rows:
    topic_key = row.get('topic_key')
    if topic_key:
        tail = 'topic: ' + str(topic_key) + ' · project: ' + str(row.get('project'))
    else:
        tail = 'project: ' + str(row.get('project'))
    lines.append(
        '- [' + str(row.get('type')) + '] ' + str(row.get('title'))
        + ' — ' + tail + ' (id: ' + str(row.get('id')) + ')'
    )

print(json.dumps({
    'injectSteps': [
        {'systemMessage': {'systemMessage': '\n'.join(lines)}}
    ]
}))
" 2>/dev/null || printf '{}\n'

exit 0
