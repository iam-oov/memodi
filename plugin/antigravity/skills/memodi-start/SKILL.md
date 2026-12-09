---
name: memodi-start
description: Activate memodi memory for the current workspace — register the folder if needed, load cross-machine memories, and summarize recent context.
disable-model-invocation: true
---

The user ran `/memodi-start` to activate memodi memory for the current workspace.

The **current working directory** (or resolved repo root if inside a git subfolder/worktree) is the default workspace boundary — register the folder the user is standing in unless they explicitly ask for its parent.

Work through these steps in order. Be terse — this is an activation command, not a conversation.

## 1. Resolve the current directory and workspace

1. Determine the current working directory (your workspace path).
2. Call `memodi_list_paths` — every path this user has registered, on every machine.
3. Call `memodi_context` with `path` set to the current working directory. Do NOT pass `project`.

**Resolving is NOT the same as being registered.** A path resolves by longest-prefix from any ancestor registration, so read the listing, not just the context result:

- **The cwd appears in the listing** (exact path, this machine) → genuinely registered. Skip step 2. Do NOT ask for a name. Go to step 3.
- **`memodi_context` resolved, but the cwd is NOT in the listing** → an ancestor is covering it. State which path and workspace are shadowing it in one line, then ask whether to register the cwd as its own workspace boundary, and WAIT. If the user declines, go to step 3.
- **`{"type": "not_started"}`** → this path has no workspace on this machine. Go to step 2.
- **`{"type": "not_authenticated"}`** → the api key is missing or invalid. Tell the user in ONE line to run `/memodi-login` (or re-run `install-agy.sh`), then STOP.

## 2. Register the workspace (only if `not_started` or user asked to carve a boundary)

Registering a folder makes it a workspace **boundary**: that folder is the root, and every repo under it becomes its own project. Offer the parent only when standing inside one repo among siblings meant to share memory — ask, never assume.

Registering the same workspace **name** on another machine (or a second path on this one) shares memories across both.

First, call `memodi_list_workspaces` to get all existing workspaces for this account.

Pick the name:
- If the user passed a workspace name argument → use it **exactly as given**.
- Else if existing workspaces were returned → let the user **select**, never retype:
  - Use `ask_question` with one option per existing workspace (exact stored name); the UI adds "Other" for creating a new workspace.
  - Map the selection back to the workspace's **exact stored name**; never translate or modify it.
- Else (no argument, no existing workspaces) → ask for a short descriptive name (e.g. `trabajo`, `personal`, `tesis`) and WAIT.

Before registering, check the listing from step 1: if the path is already covered by an ancestor, name that ancestor and workspace so the user knows this creates a new boundary.

Register the confirmed folder:

`memodi_workspace_start(path=<cwd>, workspace=<name>)`

State plainly what was registered: `workspace "<name>" → <cwd>`.

## 3. Load cross-machine memories

Call `memodi_context` with `path` (cwd) to load recent workspace observations and the last session summary.

Do NOT call `memodi_session_start`. The `SessionStart` hook owns the session lifecycle; from the next session on it opens one automatically. For this conversation, `/memodi-end` creates and closes a session on the spot so the summary is never lost.

Give the user a **short** recap and stop:
- workspace name → project resolved
- last session goal (if any)
- how many observations were loaded, and 2–3 of the most relevant titles
