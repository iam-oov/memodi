---
name: memodi-logout
description: Revoke this machine's memodi api key server-side and clean up local Antigravity and shell config so memories stop loading here.
disable-model-invocation: true
---

The user ran `/memodi-logout` to log out of memodi on this machine.

Work through these steps in order. Be terse — this is a closing command, not a conversation.

## 1. Close the active session first (if any)

Call `memodi_context` with `path` set to the resolved repo root (or current working directory). Do NOT pass `project`.

- **Resolved** (returns `observations` / `last_session`) → write a brief `## Goal` / `## Accomplished` summary from this conversation and call `memodi_session_end` with `path`, that summary, and `client_session_id` if the `SessionStart` protocol provided one.
- **`{"type": "not_started"}`** or **`{"type": "not_authenticated"}`** → no session to close. Continue to step 2.

## 2. Revoke the key

Call `memodi_logout` with no arguments.

- Authenticated → returns `{"revoked": true, "email": "<email>"}`. Note the email for step 4.
- **`{"type": "not_authenticated"}`** → the key was already dead. Say so in one line, then continue to step 3 anyway so local cleanup still happens.

## 3. Local cleanup

Detect the shell rc file based on `$SHELL`: `zsh` → `~/.zshrc`; `bash` → `~/.bash_profile` if it exists, else `~/.bashrc`; anything else → `~/.profile`.

Strip the memodi-managed block from that file using `run_command`:

```sh
rc="<detected rc file>"
awk '
  /^# >>> memodi env >>>$/ {skip=1}
  skip==0 {print}
  /^# <<< memodi env <<<$/ {skip=0}
' "$rc" > "${rc}.memodi.tmp" && mv "${rc}.memodi.tmp" "$rc"
```

Then remove the Antigravity MCP server entry:

```sh
agy mcp remove memodi 2>/dev/null || true
```

## 4. Confirm

Tell the user in a few short lines:
- Logged out (include the email from step 2, if returned).
- Restart `agy` (and reload the shell) for this to take effect.
- To log in again — same account or another — run `/memodi-login`.
- Memories are per-account: another account starts with its own memories, never the previous one's.
