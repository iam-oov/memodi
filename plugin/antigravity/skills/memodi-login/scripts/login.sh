#!/bin/sh
# Memodi — Re-login helper for Antigravity (agy)
#
# Runs the loopback browser login listener, persists MEMODI_API_KEY and
# MEMODI_MACHINE to the shell rc file, and updates the global Antigravity MCP
# server entry with eager core tools. Never prints the API key.

set -e

MEMODI_BASE_URL="${MEMODI_BASE_URL:-https://memodi.valdoh.com}"
MEMODI_URL="${MEMODI_BASE_URL}/mcp"
LOGIN_URL="${MEMODI_BASE_URL}/login"

MARKER_START="# >>> memodi env >>>"
MARKER_END="# <<< memodi env <<<"

detect_rc() {
  case "$(basename "${SHELL:-/bin/sh}")" in
    zsh)  echo "$HOME/.zshrc" ;;
    bash) if [ -f "$HOME/.bash_profile" ]; then echo "$HOME/.bash_profile"; else echo "$HOME/.bashrc"; fi ;;
    *)    echo "$HOME/.profile" ;;
  esac
}

persist_env() {
  rc="$1"
  tmp="${rc}.memodi.tmp"
  touch "$rc"
  awk -v s="$MARKER_START" -v e="$MARKER_END" '
    $0==s {skip=1}
    skip==0 {print}
    $0==e {skip=0}
  ' "$rc" > "$tmp"
  {
    printf '%s\n' "$MARKER_START"
    printf 'export MEMODI_API_KEY="%s"\n' "$MEMODI_API_KEY"
    printf 'export MEMODI_MACHINE="%s"\n' "$MEMODI_MACHINE"
    printf '%s\n' "$MARKER_END"
  } >> "$tmp"
  mv "$tmp" "$rc"
}

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 not found. Install it to use /memodi-login."
  exit 1
fi

if ! command -v agy >/dev/null 2>&1; then
  echo "Error: agy CLI not found. Install Antigravity CLI first."
  exit 1
fi

LOGIN_OUT=$(python3 "$(dirname "$0")/login_listener.py" "$LOGIN_URL") || LOGIN_OUT=""

if [ -z "$LOGIN_OUT" ]; then
  echo "Login timed out or failed. Run install-agy.sh and paste your key manually."
  exit 1
fi

MEMODI_API_KEY="${LOGIN_OUT%% *}"
MEMODI_EMAIL="${LOGIN_OUT#* }"
MEMODI_MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"

RC_FILE="$(detect_rc)"
persist_env "$RC_FILE"

agy mcp remove memodi 2>/dev/null || true
agy mcp add --type http \
  -H "X-Memodi-Api-Key: ${MEMODI_API_KEY}" \
  -H "X-Memodi-Machine: ${MEMODI_MACHINE}" \
  memodi "$MEMODI_URL"

MCP_CONFIG="$HOME/.gemini/config/mcp_config.json"
if [ -f "$MCP_CONFIG" ]; then
  python3 - "$MCP_CONFIG" <<'PYEOF' 2>/dev/null || true
import json, sys
path = sys.argv[1]
with open(path) as f:
    cfg = json.load(f)
server = cfg.get("mcpServers", {}).get("memodi")
if isinstance(server, dict):
    tools = server.setdefault("tools", {})
    for name in (
        "memodi_save",
        "memodi_search_hybrid",
        "memodi_context",
        "memodi_workspace_start",
        "memodi_ping",
        "memodi_relate",
        "memodi_list_todos",
        "memodi_resolve_todo",
    ):
        entry = tools.setdefault(name, {})
        if isinstance(entry, dict):
            entry["eager"] = True
    with open(path, "w") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
PYEOF
fi

echo "Logged in as ${MEMODI_EMAIL}"
echo "Updated ${RC_FILE} and the memodi MCP server entry."
echo "Restart agy (and reload your shell) to apply."
