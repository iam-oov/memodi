#!/bin/sh
# memodi — Uninstaller for Antigravity (agy)
#
# Removes the MCP server, Antigravity plugin, and mcp(memodi/*) permission.
#
# Usage:
#   curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/uninstall-agy.sh | sh

set -e

if ! command -v agy >/dev/null 2>&1; then
  echo "Error: agy CLI not found."
  exit 1
fi

echo "Uninstalling memodi from Antigravity..."

echo "[1/4] Removing MCP server..."
agy mcp remove memodi 2>/dev/null || true

echo "[2/4] Uninstalling plugin..."
agy plugin uninstall memodi 2>/dev/null || true

echo "[3/4] Removing permissions..."
AGY_SETTINGS="$HOME/.gemini/antigravity-cli/settings.json"
if [ -f "$AGY_SETTINGS" ] && grep -q '"mcp(memodi/\*)"' "$AGY_SETTINGS" 2>/dev/null; then
  python3 - "$AGY_SETTINGS" <<'PYEOF' 2>/dev/null || true
import json, sys
path = sys.argv[1]
with open(path) as f:
    cfg = json.load(f)
allow = cfg.get("permissions", {}).get("allow", [])
if "mcp(memodi/*)" in allow:
    allow.remove("mcp(memodi/*)")
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PYEOF
fi

echo "[4/4] Removing startup digest wrapper from shell rc..."
case "$(basename "${SHELL:-/bin/sh}")" in
  zsh)  RC_FILE="$HOME/.zshrc" ;;
  bash) if [ -f "$HOME/.bash_profile" ]; then RC_FILE="$HOME/.bash_profile"; else RC_FILE="$HOME/.bashrc"; fi ;;
  *)    RC_FILE="$HOME/.profile" ;;
esac
if [ -f "$RC_FILE" ] && grep -q '^# >>> memodi agy digest >>>$' "$RC_FILE" 2>/dev/null; then
  TMP_RC="${RC_FILE}.memodi.tmp"
  awk '
    /^# >>> memodi agy digest >>>$/ {skip=1}
    skip==0 {print}
    /^# <<< memodi agy digest <<<$/ {skip=0}
  ' "$RC_FILE" > "$TMP_RC" && mv "$TMP_RC" "$RC_FILE"
fi

echo ""
echo "Done! Restart agy (and reload your shell) to apply changes."
echo ""
echo "Note: MEMODI_API_KEY and MEMODI_MACHINE in your shell profile"
echo "(~/.zshrc or ~/.bashrc) were not removed. Delete them manually"
echo "if you no longer use Memodi with another client."
