# Headless clients

A headless client is a program that uses memodi without a person at the keyboard: a
review bot, a scheduled job, a coordinator. This page is the required setup for one, and
the behaviours of memodi it has to design around.

The interactive plugins (Claude Code, Codex) are covered in the [README](../README.md).

## The one rule

**The model never receives memodi tools. The harness calls memodi and hands the model
only the text it needs.**

An api key carries no scope. Any key can read, write and delete every workspace of its
user. A client that reads content it does not control (a diff, a ticket, a web page) and
can also write somewhere public can be talked into copying memories out.

A tool allowlist does not close this, because the gaps are not only the obvious
destructive tools:

- `memodi_workspace_start` attaches a new path to any workspace of the user by name, so a
  model that can call it can reach a workspace the client was never pointed at.
- `path` is chosen by the caller. Passing the registered root instead of a repo reads the
  whole workspace.
- Tools that take no `path` are not bound to a workspace at all: `memodi_search_global`,
  `memodi_list_workspaces`, `memodi_list_projects`, `memodi_list_paths`,
  `memodi_delete_workspace`, `memodi_rename_workspace`, `memodi_purge_workspace`,
  `memodi_merge_projects`, `memodi_logout`. `memodi_list_todos` reaches every workspace
  with `all_workspaces=true`.

So the harness does the reading and the writing:

1. Before the model runs, the harness reads what the model needs and puts it in the
   prompt.
2. If the model must write, it gets one narrow tool of the client's own (for example
   `propose_note`). The harness validates the arguments, fixes `path`, and makes the
   memodi call.

Per-key scoping (a key limited to one workspace and a set of tools) does not exist yet.
Until it does, a headless client should only process content its owner trusts.

## Setup

1. **Key.** Log in at `/login` in a browser and copy the `mmd_…` key into the client's
   secret store. Each login mints a new key and leaves the others valid. To revoke it,
   call `memodi_logout` with that key.
2. **Machine.** Send a fixed `X-Memodi-Machine` header that no other client uses, for
   example `review-bot`. Path registration is per machine, so this keeps the client's
   paths apart from every laptop's.
3. **Root.** Register one root once, with `memodi_workspace_start(path="/review-bot",
   workspace="<existing workspace name>")`. The folder does not need to exist: memodi only
   compares path prefixes. Use the workspace name exactly as `memodi_list_workspaces`
   returns it, or a new workspace is created.
4. **Per-repo path.** On every call pass `path="/review-bot/<repo>"` and leave `project`
   out. The project is the last path segment, lowercased, so `<repo>` must be the folder
   name people use for that repo on their machines.

Things that follow from step 4:

- Passing `project` explicitly narrows the read to that project and drops what the
  workspace root shares with every repo.
- Two repos with the same folder name resolve to the same project, whatever group or
  organisation they live in.
- A save from another repo with the same `topic_key` creates a second observation. An
  upsert only ever reaches the caller's own project.

## Keeping the client's data out of people's sessions

Save reference data the client owns with `type="rule"`. A rule defaults to the
`on_demand` horizon, and an on-demand observation:

- is never loaded by `memodi_context`,
- is never injected by the per-prompt hook,
- is never offered as `related` when someone saves an ordinary note,
- never takes part in consolidation clusters,
- is returned by search only when `type="rule"` is passed, and by
  `memodi_list_observations` only when `type="rule"` or `horizon="on_demand"` is passed.

Use `type="rule"` and no other type for this. Filtering by an ordinary type never
reaches on-demand observations, so a person running `memodi_search(type="incident")`
does not see a client's shelved incidents, and neither does the client: an on-demand
observation of another type is reachable only by id or by listing with
`horizon="on_demand"`.

Any other horizon puts the observation in front of every session in that repo.

## Reading

| Need | Tool |
|---|---|
| Every observation that matches, with content | `memodi_list_observations(path, type=, horizon=, metadata=)` |
| The closest matches to a text | `memodi_search_hybrid(path, query, type=, metadata=)` |
| One observation by id | `memodi_get_observation(path, observation_id)` |

`metadata` keeps observations whose stored metadata contains every key and value given,
nested ones included: `metadata={"status": "active", "source": {"author": "ana"}}`.

`memodi_list_observations` returns at most 200 per call. When `has_more` is true, call
again with `offset=next_offset`.

Matching that depends on the client's own data, such as path globs against a list of
changed files, belongs in the client: list the candidates and filter them there.

## Writing

### Saving replaces the whole observation

A `memodi_save` with a `topic_key` that already exists overwrites the title, the content
and the type. If `metadata` is passed, it replaces every stored key.

A client that keeps state in metadata (a status, a counter, who confirmed it) must
therefore:

- look for an existing observation before saving, and not save over one that a person
  has confirmed or edited;
- on a first save, check `revision_count == 1` in the response before writing initial
  state;
- never delete an observation to mean "rejected". An upsert only sees live observations,
  so a deleted key is free again and the same note comes back. Record the rejection as
  state instead.

A `topic_key` only deduplicates when the caller produces the identical key again. Do not
rely on a model to regenerate a slug: search first and reuse the key that was found.

### Changing state without rewriting

`memodi_update_metadata(path, observation_id, set=, unset=, increment=)` changes metadata
and nothing else. No new revision, no re-embedding, and every key not named is kept.

- `set` writes keys, each replacing its stored value as a whole.
- `unset` removes keys.
- `increment` adds to counters, for example `{"applied": 1}`. A missing counter starts at
  0 and a negative number subtracts. Concurrent increments never lose an update.

All changes in one call apply together or not at all. Keys are top-level only, so keep
counters flat (`applied`, not `stats.applied`). `affects` cannot be changed here.

A call with `set` or `unset` moves `updated_at`. A call with only `increment` does not.

### Write the findable part first

The embedding covers the title and roughly the first 100 tokens of the content: the model
truncates its input at 128 tokens. Semantic search and `related` see nothing after that.
Put the statement that should be found first, and examples, sources and links last.
Keyword search covers the whole content.
