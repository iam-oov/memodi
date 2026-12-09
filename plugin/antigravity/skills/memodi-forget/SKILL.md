---
name: memodi-forget
description: Un-register a folder from memodi on this machine — memories are preserved, only the local path mapping is removed.
disable-model-invocation: true
---

The user ran `/memodi-forget` to drop a workspace registration on this machine.

Work through these steps in order. Be terse — this is a repair command, not a conversation.

## 1. Show what is registered here

Call `memodi_list_paths`. Filter to THIS machine — a registration on another machine cannot be dropped from here.

The target is the path argument if the user gave one, otherwise the current working directory.

- **Target is in the listing** → this is the row to drop. Go to step 2.
- **Target is NOT in the listing** → there is nothing to forget: the path only resolves through an ancestor registration. Name which ancestor path and workspace cover it in one line, and STOP. Do not forget the ancestor — that would un-register every other folder under it. If the user wants a separate workspace for this folder, point them to `/memodi-start`.
- **The listing is empty for this machine** → say memodi is not registered on this machine and STOP.

## 2. Say what changes, then WAIT

State, in at most three lines:
- the exact path and workspace about to be dropped
- **what the path will resolve to afterwards** — check the listing for the longest remaining ancestor. If one exists, name it and its workspace (the folder falls back to it). If none exists, say the folder becomes `not_started` and memory goes silent there.
- that memories are NOT deleted: the workspace, projects, and observations stay intact; only the local path mapping is dropped.

Then ASK for confirmation and WAIT. Do not proceed before the user confirms.

## 3. Forget it

Call `memodi_workspace_forget` with the target `path`.

- `{"forgotten": true, ...}` → done.
- `{"forgotten": false, ...}` → the row was already gone; say so in one line.

## 4. Confirm

One or two lines: what was dropped, and what the folder resolves to now. If it fell back to an ancestor and that is not what the user wanted, point them to `/memodi-start`.

If the current session was running against the workspace just dropped, note that the change takes effect on the next session.
