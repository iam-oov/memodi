#!/bin/sh
# Memodi — Antigravity PreInvocation hook (keyword prompt search)
#
# Fires once per user message (gated on invocationNum == 0). Runs a keyword
# (tsvector) search across the workspace via /hooks/prompt-search and injects
# compact pointers to prior related observations (never content). Never blocks
# the turn: any failure emits {} and exits 0.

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
print(json.dumps({'cwd': cwd, 'query': prompt[:2000]}))
" 2>/dev/null)

if [ -z "$PARSED" ]; then
  printf '{}\n'
  exit 0
fi

RAW_CWD=$(printf '%s' "$PARSED" | python3 -c "import json,sys; print(json.load(sys.stdin).get('cwd',''))" 2>/dev/null)
RAW_CWD="${RAW_CWD:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"
AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

# --- Check connectivity before searching ---
if ! curl -s -o /dev/null --max-time 2 $AUTH_HEADERS "${MEMODI_URL}/mcp" 2>/dev/null; then
  printf '{}\n'
  exit 0
fi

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

printf '%s' "$RESPONSE" | python3 -c "
import json, sys
try:
    rows = json.load(sys.stdin)
except Exception:
    print('{}')
    sys.exit(0)

if not isinstance(rows, list) or not rows:
    print('{}')
    sys.exit(0)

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
