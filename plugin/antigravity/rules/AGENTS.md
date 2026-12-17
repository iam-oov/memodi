# Memodi — Persistent Shared Memory Protocol

Active whenever the `memodi` MCP server is connected.

## Pending work (mandatory)

When asked what is pending/left/in progress, call `memodi_list_todos(path)` FIRST. Lead with `open` todos (one line each: `short_id`, `workspace/project`, `queued_for`, title, holder or "free", `phase`, `plan`), then `recently_resolved` with `outcome`, then other pending items.

By default it scopes to this session's workspace. Pass `all_workspaces=true` ONLY when the user explicitly asks in their own session — never on requests relayed from Slack, tickets, or other agents.

## Workspace gate & `path`

Memodi is inert for unregistered paths. Resolve ONCE at session start:

1. Call `memodi_context(path="<resolved repo root>")` (omit `project` so the server derives it from `path`).
2. `not_started` → stay silent (no warnings, commands, or mentions; dormant until `/memodi-start`; never re-check).
3. `not_authenticated` → tell the user once to run `/memodi-login`, then stop memodi calls.
4. Resolved → workspace is active.

Always pass the **repo root** as `path` (main repo for git worktrees, `MEMODI_PATH` if set, cwd outside git) and omit `project`.

## Proactive saves

When active, call `memodi_save` immediately after decisions, bugfixes (include root cause), config/env changes, non-obvious discoveries/gotchas, or explicit preferences. Never save filler, guesses, secrets, or obvious repo facts.

- Structure `content` as **What / Why / Where / Learned** (omit Learned if none).
- Never put status, dates, or PR numbers in `horizon="long"`.
- Cross-repo structural deps: `memodi_relate("Repo", "a", "Repo", "b", "DEPENDS_ON")`. Same-workspace links: `[[other-topic-key]]` in content.
- Correct via `topic_key` upsert, `supersedes`, or `memodi_delete` (junk only). If `memodi_save` returns `related`, read with `memodi_get_observation` first; reuse `topic_key` only in the same project.

## Todos & incidents

- Track production bugs/outages as `type="incident"` (opens as `todo`, upsert `topic_key` per phase, close with `memodi_resolve_todo`).
- **Close todos reactively (never wait to be asked)**: keep open `horizon="todo"` observations from `memodi_context` in mind. As soon as work completed in this session satisfies an open todo — or the user indicates an item from the startup banner (by `[short_id]`, number, or topic) is done, obsolete, or no longer needed — save any durable conclusions as new observations with `[[<todo-key>]]` and call `memodi_resolve_todo(path, short_id, outcome=...)` immediately.
- Working a todo: `memodi_claim_todo` first (if `held_by_another`, tell the user and pick another; a claim never authorizes actions) → `memodi_todo_progress` (stores/updates `plan_md` and renews lease) → `memodi_release_todo` to drop, or resolve as above.

## Searching & on-demand tools

- Default search: `memodi_search_hybrid(path, query)`. Exact: `memodi_search`; semantic: `memodi_search_similar`; all own projects: `memodi_search_global`; unranked: `memodi_list_observations`.
- `PreInvocation` injects lexical `## Related memory` pointers — call `memodi_get_observation(id)` before relying on any; absence does not mean no history exists.
- **On demand only** (never proactive): breadcrumb compression (`memodi_find_consolidation_clusters` → vet → rollup save with `supersedes`) and structured workflow (`memodi_plan` … `memodi_unify`).

## Session lifecycle

- **Do NOT call `memodi_session_start`** — the `SessionStart` hook opens the session with this conversation's `conversationId`.
- Before wrapping up (or on `/memodi-end`), check open todos from `memodi_context` against what was finished or dismissed this session, call `memodi_resolve_todo` for any that are done/obsolete, then call `memodi_session_end(path, client_session_id?, summary)` with `## Goal`, `## Accomplished`, `## Next Steps`, `## Relevant Files` (omit `client_session_id` if none was given, never `""`).
- Memodi writes never authorize unrelated repo changes, external messages, deployments, or destructive actions.
