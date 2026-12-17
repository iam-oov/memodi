#!/bin/sh
# memodi — Plugin installer for Antigravity (agy)
#
# Installs the native Antigravity plugin (always-on rules, session/prompt hooks,
# and /memodi-* slash commands), configures the remote MCP server with eager
# core tools, grants mcp(memodi/*) permission, and persists credentials to your
# shell rc file.
#
# Usage:
#   ./install-agy.sh
#
# Or via curl:
#   curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install-agy.sh | sh
#
# Set MEMODI_API_KEY beforehand for a non-interactive/headless install.

set -e

MEMODI_BASE_URL="${MEMODI_BASE_URL:-https://memodi.valdoh.com}"
MEMODI_URL="${MEMODI_BASE_URL}/mcp"
LOGIN_URL="${MEMODI_BASE_URL}/login"
REPO_TARBALL_URL="https://github.com/iam-oov/memodi/archive/refs/heads/main.tar.gz"
LOGIN_HELPER_URL="https://raw.githubusercontent.com/iam-oov/memodi/main/plugin/antigravity/skills/memodi-login/scripts/login_listener.py"

MARKER_START="# >>> memodi env >>>"
MARKER_END="# <<< memodi env <<<"
AGY_WRAPPER_START="# >>> memodi agy digest >>>"
AGY_WRAPPER_END="# <<< memodi agy digest <<<"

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

persist_agy_wrapper() {
  rc="$1"
  tmp="${rc}.memodi.tmp"
  touch "$rc"
  awk -v s="$AGY_WRAPPER_START" -v e="$AGY_WRAPPER_END" '
    $0==s {skip=1}
    skip==0 {print}
    $0==e {skip=0}
  ' "$rc" > "$tmp"
  cat >> "$tmp" <<'EOF'
# >>> memodi agy digest >>>
agy() {
  if [ -t 1 ] && [ -x "$HOME/.gemini/config/plugins/memodi/scripts/print-digest.sh" ]; then
    _memodi_show=1
    for _arg in "$@"; do
      case "$_arg" in
        -p|--print|--prompt|--help|-h|--version|mcp|plugin|plugins|acp|agent|agents|changelog|conversations|help|install|mic-serve|models|remote-control|update|usage)
          _memodi_show=0
          break
          ;;
      esac
    done
    [ "$_memodi_show" = "1" ] && "$HOME/.gemini/config/plugins/memodi/scripts/print-digest.sh" "$PWD"
    unset _memodi_show _arg
  fi
  command agy "$@"
}
# <<< memodi agy digest <<<
EOF
  mv "$tmp" "$rc"
}

TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT HUP INT TERM

SCRIPT_DIR=""
if [ -n "$0" ] && [ -f "$0" ]; then
  SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
fi

echo "[1/5] Logging in..."

if ! command -v agy >/dev/null 2>&1; then
  echo "Error: agy CLI not found. Install Antigravity CLI first."
  exit 1
fi

if [ -n "$MEMODI_API_KEY" ]; then
  PROBE_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
    -X POST \
    -H "X-Memodi-Api-Key: ${MEMODI_API_KEY}" \
    -H "Content-Type: application/json" \
    -d '{"path": "/", "query": "login probe"}' \
    "${MEMODI_BASE_URL}/hooks/prompt-search" 2>/dev/null) || PROBE_CODE=""
  if [ "$PROBE_CODE" = "401" ]; then
    echo "      MEMODI_API_KEY in your environment is no longer valid — starting a fresh login."
    MEMODI_API_KEY=""
  else
    echo "      Using MEMODI_API_KEY from your environment (no login needed)."
    echo "      To log in as a different account: unset MEMODI_API_KEY and run again."
  fi
fi

if [ -z "$MEMODI_API_KEY" ] && command -v python3 >/dev/null 2>&1; then
  LOCAL_LISTENER="${SCRIPT_DIR}/plugin/antigravity/skills/memodi-login/scripts/login_listener.py"
  if [ -n "$SCRIPT_DIR" ] && [ -f "$LOCAL_LISTENER" ]; then
    LOGIN_OUT=$(python3 "$LOCAL_LISTENER" "$LOGIN_URL") || LOGIN_OUT=""
  else
    TMP_DIR="${TMP_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/memodi-agy.XXXXXX")}"
    LOGIN_HELPER="${TMP_DIR}/login_listener.py"
    if curl -sf "$LOGIN_HELPER_URL" -o "$LOGIN_HELPER"; then
      LOGIN_OUT=$(python3 "$LOGIN_HELPER" "$LOGIN_URL") || LOGIN_OUT=""
    fi
  fi
  if [ -n "$LOGIN_OUT" ]; then
    MEMODI_API_KEY="${LOGIN_OUT%% *}"
    MEMODI_EMAIL="${LOGIN_OUT#* }"
  fi
fi

if [ -z "$MEMODI_API_KEY" ]; then
  echo "memodi needs a per-user api key before it can be installed."
  echo "Log in with Google here if you don't have one yet:"
  echo ""
  echo "  ${LOGIN_URL}"
  echo ""
  if [ -r /dev/tty ]; then
    printf "Paste your memodi api key (mmd_...): " > /dev/tty
    stty -echo < /dev/tty 2>/dev/null || true
    read MEMODI_API_KEY < /dev/tty
    stty echo < /dev/tty 2>/dev/null || true
    printf "\n" > /dev/tty
  fi
fi

if [ -z "$MEMODI_API_KEY" ]; then
  echo "Error: no api key provided."
  echo "Run again and paste your key, or export MEMODI_API_KEY beforehand."
  exit 1
fi

if [ -n "$MEMODI_EMAIL" ]; then
  echo "Logged in as $MEMODI_EMAIL"
fi

MEMODI_MACHINE="${MEMODI_MACHINE:-$(hostname 2>/dev/null)}"

# --- Install or update the Antigravity plugin (rules + hooks + /memodi-* skills) ---
echo "[2/5] Installing Antigravity plugin..."
PLUGIN_DIR="${MEMODI_PLUGIN_DIR:-}"
if [ -z "$PLUGIN_DIR" ] && [ -n "$SCRIPT_DIR" ] && [ -f "${SCRIPT_DIR}/plugin/antigravity/plugin.json" ]; then
  PLUGIN_DIR="${SCRIPT_DIR}/plugin/antigravity"
fi

if [ -z "$PLUGIN_DIR" ]; then
  TMP_DIR="${TMP_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/memodi-agy.XXXXXX")}"
  TARBALL="${TMP_DIR}/memodi.tar.gz"
  curl -sfL "$REPO_TARBALL_URL" -o "$TARBALL"
  tar -xzf "$TARBALL" -C "$TMP_DIR"
  PLUGIN_DIR=$(find "$TMP_DIR" -maxdepth 4 -path '*/plugin/antigravity' -type d | head -n 1)
fi

if [ -z "$PLUGIN_DIR" ] || [ ! -f "${PLUGIN_DIR}/plugin.json" ]; then
  echo "Error: could not locate plugin/antigravity/plugin.json."
  exit 1
fi

agy plugin uninstall memodi >/dev/null 2>&1 || true
agy plugin install "$PLUGIN_DIR"
agy plugin enable memodi >/dev/null 2>&1 || true

# --- Configure MCP server connection ---
echo "[3/5] Configuring MCP server..."
agy mcp remove memodi >/dev/null 2>&1 || true
agy mcp add --type http \
  -H "X-Memodi-Api-Key: ${MEMODI_API_KEY}" \
  -H "X-Memodi-Machine: ${MEMODI_MACHINE}" \
  memodi "$MEMODI_URL"

# Mark the 8 core tools as eager so they are always ready without lazy lookup
MCP_CONFIG="$HOME/.gemini/config/mcp_config.json"
if [ -f "$MCP_CONFIG" ] && command -v python3 >/dev/null 2>&1; then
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

# --- Add wildcard permission for all memodi MCP tools ---
echo "[4/5] Adding permissions..."
AGY_SETTINGS="$HOME/.gemini/antigravity-cli/settings.json"
if command -v python3 >/dev/null 2>&1; then
  mkdir -p "$(dirname "$AGY_SETTINGS")"
  python3 - "$AGY_SETTINGS" <<'PYEOF' 2>/dev/null || echo '  Warning: could not add permissions automatically. Add "mcp(memodi/*)" to ~/.gemini/antigravity-cli/settings.json manually.'
import json, os, sys
path = sys.argv[1]
if os.path.exists(path) and os.path.getsize(path) > 0:
    with open(path) as f:
        cfg = json.load(f)
else:
    cfg = {}
allow = cfg.setdefault("permissions", {}).setdefault("allow", [])
if "mcp(memodi/*)" not in allow:
    allow.append("mcp(memodi/*)")
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PYEOF
fi

# --- Persist env vars and startup digest wrapper to shell rc ---
echo "[5/5] Persisting environment and startup digest wrapper to your shell rc..."
RC_FILE="$(detect_rc)"
persist_env "$RC_FILE"
persist_agy_wrapper "$RC_FILE"

echo ""
echo "Done! Installed memodi for Antigravity and wrote MEMODI_API_KEY and MEMODI_MACHINE to ${RC_FILE}."
echo ""
echo "Next:"
echo "  1. Reload your shell:   source ${RC_FILE}   (or open a new terminal)"
echo "  2. Start a new agy session, then run:  /memodi-start"
echo ""
echo "     If this folder is already registered on this machine (e.g. from Claude Code),"
echo "     memodi loads automatically in your next agy session with no extra setup."
