# memodi — Memoria Distribuida

## What is this?

MCP server (Python) that gives Antigravity (`agy`), Codex, and Claude Code persistent, distributed memory across workspaces and projects. The coding agent is the brain — memodi is the persistence layer.

## Architecture

```
Local dev:  Codex / Claude Code ──HTTP──► memodi-server (docker compose) ──► PostgreSQL (docker)
Production: Codex / Claude Code ──HTTPS──► Cloudflare Tunnel ──► memodi-server (uv + systemd, x86 home server) ──► PostgreSQL (native)
```

### Storage layers (PostgreSQL)

| Layer | Extension | Purpose | Status |
|-------|-----------|---------|--------|
| Document Store | JSONB | State, tasks, decisions, metadata | Done |
| Full-text Search | tsvector (simple) | Keyword search multi-language | Done |
| Workflow Engine | JSONB | Plan/Apply/Verify/Unify cycle | Done |
| Workspace Scoping | FK relations | Multi-workspace isolation | Done |
| Vector Search | pgvector | Semantic similarity (cosine, HNSW, 384d) | Done |
| Knowledge Graph | Apache AGE | Dependencies, impact analysis (Cypher) | Done |

## Tech Stack

- **Language**: Python 3.12+
- **MCP SDK**: FastMCP (streamable-http transport)
- **Database**: PostgreSQL 16+ (pgvector + Apache AGE)
- **Embeddings**: paraphrase-multilingual-MiniLM-L12-v2 via fastembed (quantized ONNX runtime, 384d, ES+EN)
- **Local infra**: Docker Compose (DB from GHCR pre-built image, server from source)
- **Production infra**: uv + systemd (`memodi.service`) on an x86 home server (migrated from the Raspberry Pi on 2026-08-13 after the PSU undervoltage incident), native PostgreSQL + pgvector + Apache AGE, Cloudflare Tunnel (native cloudflared, TLS + DNS at `memodi.valdoh.com`); see `docs/pi-setup.md` (written for the Pi, same steps apply)
- **Config**: System env vars with MEMODI_ prefix

## Auth Model

Real per-user accounts, not a single shared key:

- Log in with Google at `/login` (public route, no MCP auth by design) — `GET /oauth/callback` completes the flow, creates or reuses the user by email, and shows the `mmd_…` api key ONCE; only its hash is stored server-side. Each login mints an additional key in `api_keys` (one user, many keys) so logging in from a second machine never invalidates the first
- `X-Memodi-Api-Key` header — the caller's identity. This IS the app-level access control; there is no other gate in front of `/mcp`, nor in front of the three plain-HTTP hook routes (`POST /hooks/session-start`, `/hooks/session-close`, `/hooks/capture`) that share the same header contract
- `X-Memodi-Machine` header — per-machine identity, used to scope path registration (`memodi_workspace_start`) so the same filesystem path can resolve to different workspaces on different machines. Path registration is also per-owner: the same path on the same machine can belong to several accounts at once, each resolving their own workspace
- `path` (the caller's cwd) is an explicit per-call parameter on every project-scoped tool — never inferred from the api key or machine
- Unregistered path → `{"type": "not_started"}`; missing or invalid key → `{"type": "not_authenticated"}` — both self-describing errors, no silent auto-creation of projects or workspaces
- Key revocation is manual and explicit: `/memodi:logout` deletes the calling key's row from `api_keys` server-side and cleans up the local config; there is no other revocation path
- Keys carry no scope: any key can read, write and delete every workspace of its user. An automated client must never hand memodi tools to its model; `docs/headless-clients.md` is the required setup
- No-paste login: `install.sh` and `/memodi:login` obtain the key via a loopback listener on `127.0.0.1:<kernel-assigned-port>` — `GET /login?port=&nonce=` redirects the browser back to it with `?key=&nonce=&email=`, so the key never touches argv, shell history, or a paste prompt; falls back to the paste flow when python3, a browser, or the round-trip itself isn't available

## CI/CD Pipeline

4 GitHub Actions workflows, single responsibility each:

| Workflow | Trigger | Purpose |
|----------|---------|---------|
| `ci.yml` | PR to main, push to main | Lint + the full test suite |
| `deploy.yml` | `ci.yml` succeeds on main | SSH to the prod host through the Cloudflare Tunnel + `uv sync` + `systemctl restart memodi` + health check |
| `release.yml` | Tag `v*` | Auto-generated changelog + GitHub Release |
| `db-image.yml` | Changes to `Dockerfile.db` | Build + push to `ghcr.io/iam-oov/memodi-db` (dev-only image) |

Deploy authenticates to Cloudflare Access with a service token (`cloudflared access ssh` as SSH ProxyCommand), then verifies `/login` returns 302 and the installed version matches `__about__.py` — otherwise it dumps the last 30 `journalctl -u memodi` logs and fails the pipeline. A GET on `/mcp` returns 406 from a healthy server; never use it as a liveness probe.

## Plugin Structure

```
plugin/claude-code/
├── .claude-plugin/plugin.json    — plugin metadata
├── hooks/hooks.json              — SessionStart / SubagentStop / SessionEnd hooks
├── scripts/resolve_path.py       — maps every hook's cwd to the repo root (subfolder, git worktree, MEMODI_PATH)
├── scripts/session-start.sh      — silent workspace resolution + session open on session start
├── scripts/session-digest.sh     — user-visible pending list (last session's next steps, max 5) at session start
├── scripts/session-end.sh        — hygiene session close on session end (plain HTTP)
├── scripts/subagent-stop.sh      — captures subagent findings (plain HTTP)
├── scripts/login_listener.py     — loopback HTTP listener for the no-paste login hand-off
├── scripts/login.sh              — backs /memodi:login (re-login, no tty paste)
├── commands/start.md             — /memodi:start (user-driven activation)
├── commands/end.md               — /memodi:end (user-driven session close with a real summary)
├── commands/login.md             — /memodi:login (re-login via the loopback listener)
├── commands/logout.md            — /memodi:logout (revoke this machine's key, clean local config)
├── commands/forget.md            — /memodi:forget (un-register a folder; memories survive)
└── skills/memory/SKILL.md        — proactive memory instructions
```

The skill tells Claude WHEN and WHY to use memory. The MCP server handles HOW.

The Codex distribution is a separate universal plugin:

```
.agents/plugins/marketplace.json       — repository marketplace
plugins/memodi/
├── .codex-plugin/plugin.json          — Codex plugin metadata
├── .mcp.json                          — remote MCP connection with env-backed headers
└── skills/memodi/SKILL.md             — activation, orientation, recall, and save workflow
```

`install-codex.sh` performs login, persists `MEMODI_API_KEY` and
`MEMODI_MACHINE`, adds this repository as a Codex marketplace, and installs the
plugin. Codex does not receive the Claude Code-specific hooks or slash commands.

The Antigravity (`agy`) distribution is a native Antigravity plugin:

```
plugin/antigravity/
├── plugin.json                         — native Antigravity plugin manifest
├── hooks.json                          — SessionStart (session open + digest) and PreInvocation (prompt search) hooks
├── rules/AGENTS.md                     — always-on memory protocol (< 24 KB limit)
├── scripts/resolve_path.py             — repo-root / git-worktree / MEMODI_PATH resolver
├── scripts/session-start.sh            — opens session via /hooks/session-start and emits protojson injectSteps
├── scripts/session-digest.sh           — fetches /hooks/digest and displays inline user_markdown (Antigravity App)
├── scripts/print-digest.sh             — prints /hooks/digest to the terminal on interactive `agy` launch
├── scripts/prompt-search.sh            — PreInvocation (invocationNum == 0) keyword search via /hooks/prompt-search
└── skills/
    ├── memodi-start/SKILL.md           — /memodi-start
    ├── memodi-end/SKILL.md             — /memodi-end
    ├── memodi-forget/SKILL.md          — /memodi-forget
    ├── memodi-login/SKILL.md           — /memodi-login (+ scripts/login.sh, login_listener.py)
    └── memodi-logout/SKILL.md          — /memodi-logout
```

`install-agy.sh` performs login, installs the plugin via `agy plugin install`, configures the global remote MCP server via `agy mcp add` (marking the 7 core tools as `eager: true`), grants `mcp(memodi/*)` in `~/.gemini/antigravity-cli/settings.json`, and persists `MEMODI_API_KEY` and `MEMODI_MACHINE` in the shell rc file.

### Activation flow (user-driven, silent otherwise)

- `session-start.sh` resolves the workspace **silently**: if the path is registered it
  auto-loads context + starts a session with no announcement; if `not_started` it does
  nothing — no onboarding nudge.
- Registration happens ONLY when the user runs `/memodi:start` (slash commands are
  namespaced as `/<plugin>:<command>`, so `commands/start.md` → `/memodi:start`). That
  command registers the workspace (attaching to an existing name shares memories
  cross-machine, since observations hang off the workspace, not the machine) and loads
  workspace-wide memory.

### Session close (two doors, two audiences)

- `/memodi:end` (MCP, model-driven) — the only way a session gets a real summary; the
  model builds Goal / Accomplished / Next Steps from the conversation and calls
  `memodi_session_end`, which requires a non-empty summary.
- `SessionEnd` hook (automation) — plain HTTP (`/hooks/session-close`), never MCP: a
  shell hook cannot reliably speak the MCP protocol (no `mcp` package outside the
  project venv). It closes ONLY the session whose `client_session_id` matches the
  Claude Code session id from the hook payload, always with a NULL summary, and never
  creates a project — a hygiene net that can never clobber a real summary or close
  another window's session.

## Conventions

- Screaming architecture: folder names describe WHAT, not HOW
- No frameworks for DI — composition root pattern
- Tests required for every tool exposed via MCP
- Conventional commits (no AI attribution)
- Migrations in src/memodi/migrations/ (package-relative)

## Apache AGE Gotchas

- Every graph op needs `LOAD 'age'` + a transaction-scoped `SET LOCAL search_path = public, ag_catalog`. Never a session-level SET, and never `"$user"`: the AGE graph is a schema named `memodi` — same as the DB role — so `"$user"` resolves to it ahead of `public` and unqualified DDL (like migrations) lands in the wrong schema
- AGE does NOT support parameterized Cypher ($1, $2) — values are interpolated
- AGE does NOT support `|` union in variable-length paths (e.g. `[:A|B*1..5]`)
- `agtype` results must be cast to JSON/text for Python consumption
- Graph creation (`ensure_graph()`) is in Python, not SQL migrations, because of LOAD requirement

## Rules

- Never expose database internals through MCP tools — Claude sees domain concepts, not SQL
- Every MCP tool must have a clear, single responsibility
- PostgreSQL is the ONLY persistence — no local files for shared state
- Credentials come from system env vars only — never hardcode, never commit
- Docker Compose for local dev only; production runs natively on the x86 home server behind a Cloudflare Tunnel
- Connection pool sets `idle_in_transaction_session_timeout=30s` — DB kills abandoned transactions automatically
