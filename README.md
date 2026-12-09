# memodi

[![CI](https://github.com/iam-oov/memodi/actions/workflows/ci.yml/badge.svg)](https://github.com/iam-oov/memodi/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/iam-oov/memodi)](https://github.com/iam-oov/memodi/releases)
[![Python](https://img.shields.io/badge/python-3.12+-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/github/license/iam-oov/memodi)](LICENSE)

English | [Español](README.es.md)

<p align="center">
  <img src="public/img/logo_repo.png" alt="memodi logo" width="600">
</p>

**Memoria Distribuida** - MCP server that gives Antigravity (`agy`), Codex, and Claude Code persistent memory across workspaces, projects, and machines. It saves decisions, bugs, and discoveries proactively and recalls them by keyword, semantics, or graph - with no extra LLM calls.

A single PostgreSQL instance does it all: document store (JSONB), semantic search (pgvector), and knowledge graph (Apache AGE).

## Where memodi shines

Your product is not one repo - it's several. The API, the worker, the billing service. And the decisions that tie them together live in your head, in old PRs, in chat threads... until they don't.

- **One memory for the whole product.** Point memodi at the folder that holds your repos - once. From then on they all share the same memory: the decision you made in `api/` is right there when you're working in `billing/`, no digging anywhere.
- **Pick up exactly where you left off.** Close a session and the next one - tomorrow, or on your other machine - opens with your pending work already on screen. The Monday "where was I?" comes pre-answered.
- **It remembers the way you ask.** By exact word, by idea ("didn't we solve something like this before?"), or by connection ("what breaks if I touch this?"). And it saves as you work - decisions, bugs, discoveries - so you never have to remember to remember.

That shared memory is a **workspace** - have as many as you need (work, personal, thesis), each isolated from the rest. `/memodi:start` in Claude Code or the `$memodi` activation flow in Codex creates one - or joins one you already use on another machine.

## Running `/memodi:start` (Claude Code)

The folder you register decides how much your repos share - it's the one decision worth getting right. `/memodi:start` registers the **folder you are standing in** by default, and one run per (machine, folder) is all it takes. Stand where you want the boundary.

```text
work/            ← /memodi:start here: one workspace, one memory
├── api/
├── billing/
└── worker/
```

Good calls:

- ✅ **The folder that holds sibling repos of the same product.** Stand in it and register it: every repo under it shares the workspace with zero further setup, each becoming its own project named after its folder - even repos you clone later.
- ✅ **A sub-tree carved out later.** A deeper registration wins over a broader one without touching it, so a folder inside an existing workspace can become its own boundary whenever you want.
- ✅ **Several folders pointing at one workspace.** More than one path on this machine, more on others - many paths, one workspace, one memory.
- ✅ **The same workspace name on your second machine.** Same name = same workspace: your desktop and your laptop read and write the same memories.
- ✅ **The repo folder itself, when it's a lone repo.** No siblings, nothing to share - a one-repo workspace is fine.

Bad calls:

- ❌ **`/memodi:start` inside each repo of the same product.** Every run creates its own isolated workspace: the decision saved in `api/` simply does not exist when you ask from `billing/`.
- ❌ **A different workspace name on the second machine.** A new name creates a fresh, empty workspace - not the one holding your memories.
- ❌ **A subfolder of an already-registered workspace** - `work/billing/` when `work/` is registered. It does not fail: it silently creates a nested workspace that shadows the parent for that subtree.

### Worktrees, subfolders and agents

The Claude Code hooks send memodi the **repo root**, not the raw folder you are standing in, so one repo always maps to one project:

- **Subfolder of a repo** (`work/api/src/billing`): resolves to `work/api`.
- **Git worktree, wherever it lives** (`~/orca/workspaces/api/fix-branch`): resolves to the main repo it was created from, so worktree workers read and write the repo's own memory with no extra registration.
- **An agent that does not run inside a repo** (a coordinator bot, a scheduled job): set `MEMODI_PATH` to the folder it should act as, e.g. `MEMODI_PATH=/home/me/work/System`.
- **Anything else** (a folder outside git): unchanged, the folder itself.

## Features

- **Proactive memory** - the agent saves observations without being asked; the instructions ship with the plugin skill
- **Hybrid search** - keyword + semantic combined with RRF, plus global search across all your projects
- **Knowledge graph** - cross-repo dependencies and transitive impact analysis ("what breaks if I change X?")
- **Auto-linking** - writing `[[topic-key]]` in an observation creates the `LINKS_TO` relation in the graph
- **Multi-machine** - one key per user; registering the same workspace on two machines shares memories between them
- **Automatic context in Claude Code** - session hooks load memory when you open the repo and inject relevant pointers on every prompt
- **Codex-native memory workflow** - the Codex plugin bundles the MCP connection and a skill for orientation, activation, recall, and proactive saves
- **Memory horizons** - every observation is `long` (durable knowledge), `medium` (decisions on how pieces relate), `short` (the work diary, loaded only for 7 days by default, `MEMODI_SHORT_HORIZON_DAYS`) or `todo` (pending until `memodi_resolve_todo`, reopened with `memodi_reopen_todo`); `memodi_context` loads by horizon so status updates never bury durable knowledge
- **Incidents** - `type="incident"` tracks a case (a production bug, an outage) as an open `todo` until it is resolved; each phase upserts the same `topic_key`, its structured `metadata` survives upserts that omit it, and `memodi_search(type="incident")` finds only cases
- **On-demand memory** - `horizon="on_demand"` (the default for `type="rule"`) keeps an observation out of every session: `memodi_context`, the per-prompt hook, `related` and consolidation never surface it, and search returns it only when `type="rule"` is passed. It is how an automated client keeps its own reference data in your workspace without it reaching your sessions; see [docs/headless-clients.md](docs/headless-clients.md)
- **Filters and metadata updates** - the path-scoped searches take `type` and `metadata` filters, `memodi_list_observations` returns every match with content, and `memodi_update_metadata` sets, unsets or atomically increments metadata keys without rewriting the observation
- **Todo claims** - a session claims a `todo` before working on it (`memodi_claim_todo`), so two sessions never take the same one; the claim expires on its own (120 minutes by default, `MEMODI_TODO_CLAIM_MINUTES`, or a per-claim `lease_minutes`), carries a readable holder label, the plan's location and its current phase, and the session-start digest shows it as `[be37] Rotate the key · in progress F-2/4 (Fix) · Mi Todo Slack, 1h20m left · plan: …`. A claim means "I am looking at this", never permission to act. Resolving takes a one-line `outcome` that points to the conclusions
- **Todo plans** - the plan for a todo lives on the todo itself (`plan_md`, written with `memodi_todo_progress`), so another session on any machine can pick it up where it stopped. Plans are scaffolding, not knowledge: they are never searched, and they are deleted `MEMODI_PLAN_GRACE_DAYS` (7) after the todo is resolved; every resolve purges every expired plan on the server. The owner reads a note and its plan in the browser at `/o/<id>`, behind the Google login and a signed session cookie (`MEMODI_SESSION_SECRET`, `MEMODI_SESSION_DAYS`); other accounts get a 404. Set `MEMODI_PUBLIC_URL` so the digest prints clickable plan links
- **Session digest in Claude Code** - opening a session prints your open todos and the pending next steps from the last session, right in the terminal
- **Inert by default** - an unregistered path returns `not_started`; projects and workspaces are never auto-created

## Codex quick start

You need a recent [Codex CLI](https://learn.chatgpt.com/docs/codex/cli) with `codex plugin` support. The installer uses the same browser login as the Claude Code installer, persists the two Memodi environment variables, adds this repository as a Codex marketplace, and installs the plugin:

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install-codex.sh | sh
```

For a headless install, obtain a key at `https://memodi.valdoh.com/login` on a machine with a browser, then run:

```bash
export MEMODI_API_KEY=mmd_...
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install-codex.sh | sh
```

The plugin carries the remote MCP configuration using `MEMODI_API_KEY` and `MEMODI_MACHINE` as environment-backed headers; credentials are never stored in the plugin manifest. Start a new Codex thread in the folder you want to remember, invoke `$memodi`, and ask it to activate the workspace. Codex will show existing workspace names before creating or attaching one.

<details>
<summary>Manual Codex install</summary>

```bash
export MEMODI_API_KEY="mmd_..."
export MEMODI_MACHINE="$(hostname)"
codex plugin marketplace add iam-oov/memodi --ref main
codex plugin add memodi@memodi
```

Persist both variables in your shell profile before opening a new Codex thread.

</details>

Upgrade by running `install-codex.sh` again, or with:

```bash
codex plugin marketplace upgrade memodi
codex plugin add memodi@memodi
```

Uninstall with:

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/uninstall-codex.sh | sh
```

The Codex plugin currently provides MCP tools and skill-driven behavior. Claude Code-only session hooks and slash commands are not installed into Codex.

## Antigravity (`agy`) quick start

You need [Antigravity CLI (`agy`)](https://antigravity.google). `install-agy.sh` installs the native Antigravity plugin (always-on rules, `SessionStart` + digest + `PreInvocation` prompt-search hooks, and `/memodi-start`, `/memodi-end`, `/memodi-forget`, `/memodi-login`, `/memodi-logout` commands), configures the remote MCP server with eager core tools, adds `mcp(memodi/*)` permission, and persists `MEMODI_API_KEY` and `MEMODI_MACHINE`:

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install-agy.sh | sh
```

Or from a local clone of this repo:

```bash
./install-agy.sh
```

For a headless install (or reusing an existing key from Claude Code / Codex):

```bash
export MEMODI_API_KEY=mmd_...
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install-agy.sh | sh
```

Start a new `agy` session in a folder you want to remember and run `/memodi-start` (if the folder is already registered on this machine from Claude Code, memory loads automatically on your next session).

Uninstall with:

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/uninstall-agy.sh | sh
```

## Claude Code quick start

You need [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and a memodi API key (one per user). `install.sh` gets you one automatically - it opens a browser to log in with Google and hands the key straight to the installer, nothing to copy or paste.

### Install

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install.sh | sh
```

### Headless install (no browser)

The browser hand-off needs a browser on the same machine: the login redirect targets the browser's own `127.0.0.1`, and the callback port is kernel-assigned, so SSH port forwarding cannot rescue it. On a headless box (an Ubuntu server over SSH, a container, CI), log in elsewhere and bring the key with you:

```bash
# on any machine with a browser: open https://memodi.valdoh.com/login and copy the mmd_... key
export MEMODI_API_KEY=mmd_...
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install.sh | sh
```

With `MEMODI_API_KEY` set, the installer validates it and skips the login step entirely. Without it, the listener waits 180s for a browser that will never answer before falling back to a paste prompt - `MEMODI_LOGIN_TIMEOUT=1` cuts that wait short.

The same key works on as many machines as you want: the key is the identity, and `X-Memodi-Machine` keeps path registration per host.

### What install.sh does

One run drives login, plugin install, MCP wiring, and permissions - no manual steps:

```
$ curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install.sh | sh
[1/6] Logging in...
Open this URL to log in:
https://memodi.valdoh.com/login?port=54231&nonce=Kx9pQ2z8mN...

Logged in as someone@example.com
Installing memodi plugin for Claude Code...
[2/6] Adding marketplace...
[3/6] Installing plugin...
[4/6] Configuring MCP server...
[5/6] Adding permissions...
[6/6] Persisting environment to your shell rc...

Done! Wrote MEMODI_API_KEY and MEMODI_MACHINE to ~/.zshrc.

Next:
  1. Reload your shell:   source ~/.zshrc   (or open a new terminal)
  2. Restart Claude Code, then run:  /memodi:start
```

A browser tab opens on that URL automatically. The key itself never appears in the terminal, your shell history, or a paste prompt - it travels from the browser redirect straight to a short-lived listener on `127.0.0.1`.

That listener binds to loopback on the machine running the installer, so the printed URL only completes the login when your browser runs on that same machine. Over SSH or on a headless box, the listener times out after 180s and the installer falls back to the paste prompt - or export `MEMODI_API_KEY` beforehand and skip login entirely.

What it touches on your machine:

- Your shell rc file (`~/.zshrc`, `~/.bash_profile`, or `~/.profile`) - a marker-delimited block with `MEMODI_API_KEY` and `MEMODI_MACHINE`
- `~/.claude.json` - the `memodi` MCP server entry
- `~/.claude/settings.json` - the `"mcp__memodi__*"` permission
- The `iam-oov/memodi` marketplace and plugin registration

Fallbacks:

| Condition                         | Result                                                   |
| --------------------------------- | -------------------------------------------------------- |
| `MEMODI_API_KEY` already exported | Login is skipped entirely                                |
| No `python3` on the machine       | Falls back to the paste prompt                           |
| No local browser (SSH, headless)  | The listener times out, then the paste prompt takes over |
| Listener times out (180s)         | Falls back to the paste prompt                           |

The loopback hand-off is a real HTTP redirect, so the one-time-use URL can land in your local browser history. `/memodi:logout` revokes the key server-side if that's a concern.

<details>
<summary>Manual install</summary>

```bash
# 1. API key in your shell profile (~/.zshrc or ~/.bashrc)
export MEMODI_API_KEY="mmd_..."

# 2. Marketplace + plugin (session hooks + skills)
claude plugin marketplace add iam-oov/memodi
claude plugin install memodi@memodi

# 3. Server connection
claude mcp add --transport http \
  -H "X-Memodi-Api-Key: $MEMODI_API_KEY" \
  -H "X-Memodi-Machine: $(hostname)" \
  --scope user \
  memodi https://memodi.valdoh.com/mcp
```

Adding `"mcp__memodi__*"` to `permissions.allow` in `~/.claude/settings.json` avoids approving tool by tool.

</details>

Restart Claude Code and run `/memodi:start`: it registers the workspace on this machine (or attaches to an existing one from another machine - same name = shared memories) and loads its memory. Once per (machine, folder); after that, memory loads silently every time you open the repo.

`/memodi:end` closes the session with a structured summary (Goal / Accomplished / Next Steps). A `SessionEnd` hook also runs on every exit as a safety net - it never overwrites a real summary.

`/memodi:logout` revokes this machine's api key and cleans up the local config - use it to switch to a different account on this machine, or to test the login flow from scratch.

`/memodi:login` logs back in without restarting from scratch - same browser hand-off as `install.sh`, no need to re-run the whole installer. It needs a browser on the same machine as Claude Code; over SSH it has no paste fallback and will fail, so use `install.sh` in a terminal there instead.

### Upgrade

The installer is idempotent - running it again pulls the latest plugin version:

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/install.sh | sh
```

Or directly:

```bash
claude plugin marketplace update memodi
claude plugin update memodi@memodi
```

### Uninstall

```bash
curl -sf https://raw.githubusercontent.com/iam-oov/memodi/main/uninstall.sh | sh
```

## Architecture

```
Codex / Claude Code ──HTTPS──► Cloudflare Tunnel ──► memodi-server ──► PostgreSQL
                       memodi.valdoh.com      home server (x86)                pgvector + AGE
```

The coding agent decides what is worth remembering; memodi persists and retrieves.

| Layer            | Extension             | Purpose                               |
| ---------------- | --------------------- | ------------------------------------- |
| Document store   | JSONB                 | State, tasks, decisions, metadata     |
| Full-text search | tsvector              | Multi-language keywords               |
| Semantic search  | pgvector (HNSW, 384d) | "have we solved something like this?" |
| Knowledge graph  | Apache AGE (Cypher)   | Dependencies, impact                  |

## Authentication

Real per-user accounts, not a shared key:

- Log in with Google at `/login` (the only route without a key); the `mmd_...` api key is shown ONCE - the server stores only its hash. Each login mints an additional key, so logging in from a second machine never invalidates the first
- `X-Memodi-Api-Key` identifies the user and is the only access control in front of `/mcp` and `/hooks/*`
- `X-Memodi-Machine` identifies the machine; paths are registered per (user, machine, path) - the same folder can resolve to different workspaces on different machines
- `path` (the caller's cwd) is an explicit parameter on every project-scoped tool
- Unregistered path → `{"type": "not_started"}`; missing or invalid key → `{"type": "not_authenticated"}`
- Switching accounts on the same machine needs no new code: a different user's key resolves to its own memories, never the previous user's. Run `/memodi:logout` to revoke this machine's key before logging in as someone else

## MCP Tools (50)

Every project-scoped tool takes `path` (the caller's cwd) and resolves it against a registered workspace.

### Memory

| Tool                                 | Description                                                                                              |
| ------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| `memodi_save`                        | Save an observation (auto-generates embedding); `affects` attributes one observation to several projects |
| `memodi_search`                      | Keyword search; `type` and `metadata` filters                                                            |
| `memodi_search_similar`              | Semantic search; `type` and `metadata` filters                                                           |
| `memodi_search_hybrid`               | Keyword + semantic with RRF; `type` and `metadata` filters                                               |
| `memodi_list_observations`           | Every observation matching `type` / `horizon` / `metadata`, with content, paged                          |
| `memodi_update_metadata`             | Set, unset or atomically increment metadata keys without touching title or content                       |
| `memodi_context`                     | Last session summary + observation pointers grouped by horizon (todo, long, medium, recent short)        |
| `memodi_search_global`               | Search across all your projects (user-scoped)                                                            |
| `memodi_backfill`                    | Embeddings for old observations                                                                          |
| `memodi_backfill_links`              | Reconcile LINKS_TO from before auto-linking (idempotent)                                                 |
| `memodi_find_consolidation_clusters` | Detect clusters of observations ready to consolidate (read-only)                                         |
| `memodi_list_projects`               | Known projects and their workspace                                                                       |
| `memodi_delete`                      | Soft-delete an observation                                                                               |
| `memodi_get_observation`             | Read an observation by id, including superseded ones                                                     |

### Knowledge graph

| Tool                     | Description                                                         |
| ------------------------ | ------------------------------------------------------------------- |
| `memodi_relate`          | Create a relation (e.g. repo-a DEPENDS_ON repo-b)                   |
| `memodi_dependencies`    | What depends on what; with `path` includes the workspace's LINKS_TO |
| `memodi_impact`          | Transitive impact; with `path` also traverses LINKS_TO              |
| `memodi_graph_overview`  | Summary of nodes and relations                                      |
| `memodi_remove_relation` | Invalidate a relation (soft delete)                                 |
| `memodi_delete_relation` | Remove a relation (hard delete)                                     |

### Workspaces

| Tool                      | Description                                                     |
| ------------------------- | --------------------------------------------------------------- |
| `memodi_workspace_start`  | Register a folder as a workspace (triggered by `/memodi:start`) |
| `memodi_list_workspaces`  | List workspaces                                                 |
| `memodi_merge_projects`   | Merge duplicate projects (dry_run by default)                   |
| `memodi_delete_workspace` | Delete a workspace                                              |
| `memodi_rename_workspace` | Rename a workspace                                              |
| `memodi_purge_workspace`  | Empty a workspace (destructive, dry_run by default)             |
| `memodi_set_coordinator`  | Let one project read every project in its workspace; no other project reads it |
| `memodi_resolve_todo`     | Close a `todo` observation once the pending work is done        |
| `memodi_reopen_todo`      | Reopen a resolved `todo`, such as an incident that came back    |
| `memodi_list_todos`       | This workspace's open todos (all with `all_workspaces`) + last 7 days resolved |
| `memodi_claim_todo`       | Take a `todo` so no other session works on it (atomic, expires)  |
| `memodi_todo_progress`    | Record the current phase of a claimed `todo`'s plan             |
| `memodi_release_todo`     | Give a claimed `todo` up without finishing it                   |

### Workflow

| Tool                  | Description                     |
| --------------------- | ------------------------------- |
| `memodi_plan`         | Create a plan                   |
| `memodi_update_plan`  | Define criteria and tasks       |
| `memodi_approve_plan` | Approve the plan, move to apply |
| `memodi_apply_done`   | Mark apply as done              |
| `memodi_verify`       | Verify the result               |
| `memodi_unify`        | Close the loop                  |
| `memodi_progress`     | Active workflow status          |
| `memodi_task_update`  | Update a task                   |

### Sessions and system

| Tool                   | Description                                                     |
| ---------------------- | --------------------------------------------------------------- |
| `memodi_session_start` | Start a session (observations auto-attach)                      |
| `memodi_session_end`   | Close a session with a structured summary (required)            |
| `memodi_logout`        | Revoke the calling api key server-side (backs `/memodi:logout`) |
| `memodi_ping`          | Server liveness                                                 |
| `memodi_status`        | Server health and PostgreSQL extensions                         |
| `memodi_version`       | Version running in production                                   |

## Graph model

```
Repo ──DEPENDS_ON──► Repo
Repo ──CONTAINS────► Module
Module ──AFFECTS───► Module
Topic ──LINKS_TO───► Topic
```

`LINKS_TO` is auto-created by writing `[[topic-key]]` in the content of a `memodi_save` that has its own `topic_key`. `Topic` is the only workspace-scoped node (identity = name + workspace_id); `Repo` and `Module` are global and created only via `memodi_relate`.

Apache AGE limitations:

- No type unions in variable-length paths (`[:A|B*1..5]`)
- No Cypher parameters - values are interpolated
- Every connection needs `LOAD 'age'` + `SET search_path`

## Local development

```bash
docker compose pull db        # pre-built image (pgvector + AGE); without pull, it compiles from source
docker compose up -d
export MEMODI_DB_USER=memodi MEMODI_DB_PASSWORD=memodi_dev
uv sync
uv run pytest -v
uv run ruff check src/ tests/
```

PR to `main` → `ci.yml` runs lint + the full test suite → on merge, `deploy.yml` deploys automatically.

## Production

Runs natively on an always-on x86 home server (PostgreSQL + pgvector + AGE, uv + systemd) behind a Cloudflare Tunnel, with push-based deploys via GitHub Actions. Setup and day-2 operations: [`docs/pi-setup.md`](docs/pi-setup.md) - written for the original Raspberry Pi host, the same steps apply.

## License

MIT
