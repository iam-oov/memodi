#!/bin/sh
# Memodi — Antigravity SessionStart digest hook
#
# Fetches a preformatted recap of the workspace's recent activity from
# /hooks/digest and displays it inline to the USER via metadata.user_markdown
# (without sending duplicate text to the model). Silent on every failure.

INPUT=$(cat)
RAW_CWD=$(printf '%s' "$INPUT" | python3 -c "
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
print(cwd)
" 2>/dev/null)
RAW_CWD="${RAW_CWD:-$PWD}"
CWD=$(python3 -I "$(dirname "$0")/resolve_path.py" "$RAW_CWD" 2>/dev/null)
CWD="${CWD:-$RAW_CWD}"

if [ -z "$MEMODI_API_KEY" ]; then
  printf '{}\n'
  exit 0
fi

MEMODI_URL="${MEMODI_URL:-https://memodi.valdoh.com}"
MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"

AUTH_HEADERS="-H X-Memodi-Api-Key:${MEMODI_API_KEY}"
[ -n "$MACHINE" ] && AUTH_HEADERS="$AUTH_HEADERS -H X-Memodi-Machine:${MACHINE}"

PAYLOAD=$(CWD="$CWD" python3 -c "
import json, os
print(json.dumps({'path': os.environ['CWD']}))
" 2>/dev/null)
if [ -z "$PAYLOAD" ]; then
  printf '{}\n'
  exit 0
fi

RESPONSE=$(curl -s --max-time 5 -X POST $AUTH_HEADERS \
  -H "Content-Type: application/json" \
  -d "$PAYLOAD" \
  "${MEMODI_URL}/hooks/digest" 2>/dev/null)
if [ -z "$RESPONSE" ]; then
  printf '{}\n'
  exit 0
fi

printf '%s' "$RESPONSE" | python3 -c "
import json, sys
try:
    digest = json.load(sys.stdin).get('digest', '')
except Exception:
    digest = ''
if isinstance(digest, str) and digest.strip():
    print(json.dumps({
        'injectSteps': [
            {
                'systemMessage': {
                    'systemMessage': '',
                    'metadata': {'user_markdown': digest},
                }
            }
        ]
    }))
else:
    print('{}')
" 2>/dev/null || printf '{}\n'

exit 0
