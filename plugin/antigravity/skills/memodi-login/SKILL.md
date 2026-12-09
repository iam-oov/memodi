---
name: memodi-login
description: Re-login to memodi without restarting from scratch — opens a browser for OAuth and updates local Antigravity and shell config without pasting keys.
disable-model-invocation: true
---

The user ran `/memodi-login` to obtain a fresh memodi api key.

Work through these steps in order. Be terse — this is an activation command, not a conversation.

## 1. Warn before opening the browser

Tell the user in ONE line that a browser tab is about to open to log in.

## 2. Run the login script

Run [scripts/login.sh](./scripts/login.sh) (located in this skill's directory, e.g. `~/.gemini/config/plugins/memodi/skills/memodi-login/scripts/login.sh`) via `run_command`. The listener waits up to 180 seconds for the browser login round-trip.

- NEVER ask the user for the api key.
- NEVER print, echo, or repeat the key yourself, anywhere.
- NEVER read the shell rc file or `~/.gemini/config/mcp_config.json` to "verify" the result — the script's own output IS the confirmation.

## 3. Relay the result

- **Exit 0** → relay the script's stdout verbatim. Do not add anything else.
- **Exit non-zero** → relay the script's message verbatim (it names `install-agy.sh` as the fallback). Do not retry automatically.
- If `run_command` itself errors unexpectedly → tell the user to open `https://memodi.valdoh.com/login` directly in a browser and re-run `install-agy.sh`.

## 4. Confirm

End with a reminder to restart `agy` (and reload the shell).
