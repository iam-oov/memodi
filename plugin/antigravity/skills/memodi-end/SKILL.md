---
name: memodi-end
description: Close the memodi session for this workspace and save a structured summary (Goal / Accomplished / Next Steps) so the next session picks up from here.
disable-model-invocation: true
---

The user ran `/memodi-end` to close out the current memodi session.

Work through these steps in order. Be terse — this is a closing command, not a conversation.

## 1. Check the workspace is active

Use the resolved repo root `path` from the `SessionStart` protocol (or the current working directory if none was given). Call `memodi_context` with that `path`. Do NOT pass `project`.

- **Resolved** (returns `observations` / `last_session`) → continue to step 2.
- **`{"type": "not_started"}`** → this path has no workspace registered on this machine. Say NOTHING about memodi — there is no session to close.
- **`{"type": "not_authenticated"}`** → the api key is missing or invalid. Tell the user in ONE line to run `/memodi-login` (or re-run `install-agy.sh`), then STOP.

## 2. Close completed or dismissed todos

Check the open `horizon="todo"` observations returned by `memodi_context` in step 1 against what actually happened in this session. For any todo clearly completed or dismissed as obsolete/no longer needed, call `memodi_resolve_todo(path, short_id, outcome=...)` with a one-line outcome (save durable conclusions first with `[[<todo-key>]]` if warranted). Do not resolve todos that are still pending.

## 3. Build the structured summary

From the actual conversation in this session — not a placeholder — write:

```markdown
## Goal
[What we were working on this session]

## Accomplished
- [Completed items with key details]

## Next Steps
- [What remains to be done]

## Relevant Files
- path/to/file — [what changed or what it does]
```

Omit a section only if it is genuinely empty (e.g. no remaining steps).

## 4. Close the session

Call `memodi_session_end` with `path` and the `summary` built in step 3. If the `SessionStart` protocol earlier in this conversation gave you a `client_session_id`, pass it here too so it closes this conversation's own session. If not (or you cannot tell), omit `client_session_id` entirely (never pass `""`).

## 5. Confirm

Reply with ONE line confirming the session closed (and mention any resolved todo short_ids if applicable). Do not restate the whole summary back to the user.
