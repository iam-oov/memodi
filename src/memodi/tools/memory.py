import json
import re
import uuid
from datetime import UTC, datetime, timedelta

from memodi.config import settings
from memodi.database import graph_repository, repository
from memodi.database.connection import ensure_schema, rollback
from memodi.tools.errors import handle_errors
from memodi.tools.scope import (
    is_at_workspace_root,
    require_workspace,
    resolve_project,
    scoped_project_names,
    scoped_session_ids,
    workspace_root_project,
)
from memodi.tools.serialization import (
    serialize_clusters,
    serialize_context_observations,
    serialize_merge_collisions,
    serialize_observation,
    serialize_observation_save,
    serialize_observations,
    serialize_prompt_search,
    serialize_related,
    serialize_session_summary,
)

INVALID_OBSERVATION_ID = "invalid observation id"

CONTEXT_LIMIT_PER_HORIZON = 10

MAX_SUPERSEDES = 20

MAX_SUPERSEDES_KEY = 64

MAX_LINKS = 20

MAX_AFFECTS = 20

MAX_METADATA_KEYS = 20

MAX_METADATA_KEY = 64

MAX_METADATA_BYTES = 16 * 1024

MAX_LIST_LIMIT = 200

RESERVED_METADATA_KEYS = frozenset({"affects"})

_LINK_RE = re.compile(r"\[\[([^\[\]]{1,256})\]\]")


def _ensure() -> None:
    ensure_schema()


def _normalize_affects(
    affects: list[str] | None,
) -> tuple[list[str] | None, str | None]:
    """Clean the caller's affects list into project names to store.

    Returns (names, reason). A reason means the list was refused while the
    observation itself still saves, matching how supersedes behaves. None means
    the caller said nothing about affects, which preserves whatever is stored;
    an empty list is an explicit request to clear it.
    """
    if affects is None:
        return None, None
    if not isinstance(affects, list):
        raise ValueError("affects must be a list of project names")
    if any(not isinstance(name, str) for name in affects):
        raise ValueError("affects must contain only strings")
    if len(affects) > MAX_AFFECTS:
        return None, "too_many"
    names: list[str] = []
    for raw in affects:
        name = repository.normalize_name(raw)
        if name and name not in names:
            names.append(name)
    return names, None


def _ensure_affected_projects(
    affects: list[str] | None, workspace_id: str
) -> list[str]:
    """Create project rows for affected names that do not exist yet.

    Auto-creating them keeps a repo that has no memories yet declarable;
    returning the ones created is what keeps a typo visible instead of
    silently swallowing the observation.
    """
    if not affects:
        return []
    existing = repository.get_project_names(workspace_id)
    created = [name for name in affects if name not in existing]
    for name in created:
        repository.get_or_create_project(name, workspace_id=workspace_id)
    return created


def _read_filters(
    type: str | None = None,
    metadata: dict | None = None,
    horizon: str | None = None,
) -> dict:
    if type and type not in repository.ALLOWED_TYPES:
        raise ValueError(
            f"type must be one of: {', '.join(sorted(repository.ALLOWED_TYPES))}"
        )
    if horizon and horizon not in repository.ALLOWED_HORIZONS:
        raise ValueError(
            f"horizon must be one of: {', '.join(repository.ALLOWED_HORIZONS)}"
        )
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("metadata must be an object of keys to match")
    return {"type": type or None, "metadata": metadata or None}


def _metadata_key(key: object) -> str:
    if not isinstance(key, str) or not key.strip():
        raise ValueError("metadata keys must be non-empty strings")
    if len(key) > MAX_METADATA_KEY:
        raise ValueError(f"metadata keys take at most {MAX_METADATA_KEY} characters")
    if key in RESERVED_METADATA_KEYS:
        raise ValueError(
            f"metadata key '{key}' is managed by memodi_save and cannot be changed here"
        )
    return key


def _metadata_changes(
    set_values: dict | None, unset: list[str] | None, increment: dict | None
) -> tuple[dict, list[str], dict[str, int]]:
    if set_values is not None and not isinstance(set_values, dict):
        raise ValueError("set must be an object of keys and values")
    if unset is not None and not isinstance(unset, list):
        raise ValueError("unset must be a list of keys")
    if increment is not None and not isinstance(increment, dict):
        raise ValueError("increment must be an object of keys and whole numbers")
    to_set = {_metadata_key(key): value for key, value in (set_values or {}).items()}
    to_unset = list(dict.fromkeys(_metadata_key(key) for key in (unset or [])))
    to_increment = {
        _metadata_key(key): amount for key, amount in (increment or {}).items()
    }
    for key, amount in to_increment.items():
        if isinstance(amount, bool) or not isinstance(amount, int) or amount == 0:
            raise ValueError(f"increment for '{key}' must be a non-zero whole number")
    names = [*to_set, *to_unset, *to_increment]
    if not names:
        raise ValueError("pass at least one of set, unset or increment")
    if len(names) != len(dict.fromkeys(names)):
        raise ValueError("a key can appear in only one of set, unset and increment")
    if len(names) > MAX_METADATA_KEYS:
        raise ValueError(f"at most {MAX_METADATA_KEYS} keys per call")
    if len(json.dumps(to_set).encode()) > MAX_METADATA_BYTES:
        raise ValueError(f"set takes at most {MAX_METADATA_BYTES} bytes of JSON")
    return to_set, to_unset, to_increment


def _search_scope(proj: dict) -> dict:
    """Project scope for a search: the caller's project and the workspace
    root's, plus whatever names the caller in metadata.affects.

    At the registered root no single repo is in scope, so nothing narrows.
    """
    if proj.get("reads_workspace"):
        return {"project_ids": None, "project_name": None, "inherited_ids": None}
    return {
        "project_ids": [proj["id"]],
        "project_name": proj["name"],
        "inherited_ids": proj["inherited_ids"],
    }


def _session_scope(proj: dict) -> list[str] | None:
    """Sessions carry no affects, so a child inherits the root's outright —
    there is no targeting to respect."""
    if proj.get("at_workspace_root"):
        return None
    return [proj["id"], *(proj["inherited_ids"] or [])]


def parse_links(content: str, own_topic_key: str | None) -> tuple[list[str], int]:
    """Extract [[topic-key]] wiki-links from content.

    Returns the deduped, capped list of valid keys (self-links and repeats
    dropped, first occurrence wins) plus a count of matches that failed the
    key charset — invalid links never fail the save, they only show up as
    skipped_invalid on the ack.
    """
    links: list[str] = []
    seen: set[str] = set()
    skipped_invalid = 0
    for match in _LINK_RE.finditer(content):
        key = match.group(1).strip()
        if not graph_repository.TOPIC_LINK_KEY_RE.match(key):
            skipped_invalid += 1
            continue
        if key == own_topic_key or key in seen:
            continue
        seen.add(key)
        links.append(key)
    return links[:MAX_LINKS], skipped_invalid


def _observation_id(value: object) -> str | None:
    """Canonical uuid string, or None when the value is unusable.

    Validating in Python keeps malformed ids away from Postgres, so a bad
    id can never surface driver text (or abort the shared transaction)
    through an MCP response.
    """
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


_SUPERSEDES_REASONS = {
    "invalid_id": "supersedes is not a valid observation id",
    "self": (
        "supersedes points at this same observation — the correction already "
        "landed in place (topic_key upsert or duplicate merge). Do not retry."
    ),
    "not_found": "old observation not found in this workspace",
    "already_deleted": "old observation is deleted",
    "already_superseded": "old observation was already superseded",
    "failed": "supersede could not be applied",
    "too_many": f"supersedes list exceeds the {MAX_SUPERSEDES}-id cap — split it "
    "into multiple saves",
}


def _supersede_reason(raw_id: object, new_id: str, workspace_id: str) -> str | None:
    """Attempt one supersede; returns None when applied, else a
    discriminated reason token. Never raises — see _apply_supersedes.
    """
    old_id = _observation_id(raw_id)
    if old_id is None:
        return "invalid_id"
    try:
        result = repository.supersede_observation(
            old_id=old_id,
            new_id=new_id,
            workspace_id=workspace_id,
        )
        return None if result["applied"] else result["reason"]
    except Exception:
        rollback()
        return "failed"


def _dedup_preserve_order(values: list) -> list:
    """First occurrence wins, keeping the caller's raw strings. Deduping on
    the canonical id collapses equivalent spellings of one uuid (case,
    hyphens, braces), which would otherwise be attempted twice and report a
    phantom already_superseded on the second spelling.
    """
    seen: set[str] = set()
    unique: list = []
    for value in values:
        key = _observation_id(value) or str(value)
        if key not in seen:
            seen.add(key)
            unique.append(value)
    return unique


def _results_key(raw_id: object) -> str:
    """The caller's own spelling, so an agent can look an outcome up by the
    string it sent — bounded and control-character-free, since this echoes
    unvalidated input back inside the hottest ack.
    """
    key = str(raw_id).replace("\x00", "")
    if len(key) > MAX_SUPERSEDES_KEY:
        return key[:MAX_SUPERSEDES_KEY] + "…"
    return key


def _apply_supersedes(
    ack: dict, supersedes: object, new_id: str, workspace_id: str
) -> None:
    """Attempt the supersede(s) and describe the outcome on an ack that is
    already backed by a committed observation.

    Nothing here may raise: the save is done, so a failure that propagated
    would make the client retry and duplicate the observation. A plain
    string keeps today's exact ack shape (supersedes_applied plus a single
    discriminated reason). A list is capped on the raw length the caller
    sent, then deduped (first occurrence wins), then each id gets the same
    per-id treatment; supersedes_applied is true only when every id
    applied, and a per-id supersedes_results map is added only when
    something did not.
    """
    if not isinstance(supersedes, list):
        reason = _supersede_reason(supersedes, new_id, workspace_id)
        ack["supersedes_applied"] = reason is None
        if reason is not None:
            ack["supersedes_reason"] = reason
            ack["supersedes_error"] = _SUPERSEDES_REASONS.get(
                reason, _SUPERSEDES_REASONS["failed"]
            )
        return

    if not supersedes:
        return

    if len(supersedes) > MAX_SUPERSEDES:
        ack["supersedes_applied"] = False
        ack["supersedes_reason"] = "too_many"
        ack["supersedes_error"] = _SUPERSEDES_REASONS["too_many"]
        return

    results = {
        _results_key(raw_id): _supersede_reason(raw_id, new_id, workspace_id)
        or "applied"
        for raw_id in _dedup_preserve_order(supersedes)
    }
    ack["supersedes_applied"] = all(value == "applied" for value in results.values())
    if not ack["supersedes_applied"]:
        ack["supersedes_results"] = results


def _attach_related(
    ack: dict,
    embedding: list[float],
    observation_id: str,
    workspace_id: str,
    include_on_demand: bool = False,
) -> None:
    """Look up existing observations similar to the one just saved and
    attach them as `related` when there is anything worth surfacing.

    Nothing here may raise, serializing the rows included: the save is
    done, so a lookup or row-shape failure must never turn into an error
    the client would retry — it just leaves the ack without a `related`
    key. The read transaction the lookup opens is closed either way, so a
    save never hands the shared connection back idle in transaction.
    """
    try:
        related = repository.find_related_observations(
            workspace_id=workspace_id,
            embedding=embedding,
            exclude_id=observation_id,
            include_on_demand=include_on_demand,
        )
        rollback()
        if related:
            ack["related"] = serialize_related(related)
    except Exception:
        rollback()


def _attach_links(
    ack: dict, content: str, topic_key: str | None, workspace_id: str
) -> None:
    """Parse [[topic-key]] wiki-links from content and reconcile this
    topic_key's outgoing LINKS_TO edges in the knowledge graph.

    Nothing here may raise: the save is done, so a graph failure must
    never turn into an error the client would retry — it just leaves the
    ack without a `links` key. Runs last in save(): nothing after this
    step issues SQL, so the shared connection is never handed back idle
    in transaction because of the read this opens.

    The sync runs whenever topic_key is present and valid, even for
    linkless content — otherwise removing the last [[link]] would never
    invalidate the stale edge. The `links` key itself is only added when
    there is something to say: unlinkable content, or a sync that found
    or changed something.
    """
    try:
        has_link_syntax = _LINK_RE.search(content) is not None
        if not topic_key:
            if has_link_syntax:
                ack["links"] = {"skipped": "no_topic_key"}
            return
        if not graph_repository.TOPIC_LINK_KEY_RE.match(topic_key):
            if has_link_syntax:
                ack["links"] = {"skipped": "invalid_topic_key"}
            return
        links, skipped_invalid = parse_links(content, topic_key)
        result = graph_repository.sync_topic_links(workspace_id, topic_key, links)
        rollback()
        if has_link_syntax or result["created"] or result["invalidated"]:
            ack["links"] = {
                "created": result["created"],
                "invalidated": result["invalidated"],
                "skipped_invalid": skipped_invalid,
            }
    except Exception:
        rollback()


@handle_errors
def save(
    path: str,
    user_id: str,
    machine: str,
    title: str,
    content: str,
    type: str,
    project: str | None = None,
    topic_key: str | None = None,
    metadata: dict | None = None,
    occurred_at: str | None = None,
    supersedes: str | list[str] | None = None,
    affects: list[str] | None = None,
    horizon: str | None = None,
) -> str:
    _ensure()
    from memodi.embeddings import generate_embedding

    if horizon is not None and horizon not in repository.ALLOWED_HORIZONS:
        raise ValueError(
            f"horizon must be one of: {', '.join(repository.ALLOWED_HORIZONS)}"
        )
    affected, affects_reason = _normalize_affects(affects)
    proj = resolve_project(user_id, machine, path, project)
    embedding = generate_embedding(f"{title} {content}")
    # Auto-attach active session if one exists
    active_session = repository.get_active_session(proj["id"])
    session_id = str(active_session["id"]) if active_session else None
    projects_created = _ensure_affected_projects(affected, proj["workspace_id"])
    obs = repository.save_observation(
        project_id=proj["id"],
        title=title,
        content=content,
        type=type,
        topic_key=topic_key,
        session_id=session_id,
        metadata=metadata,
        embedding=embedding,
        occurred_at=occurred_at,
        affects=affected,
        horizon=horizon,
    )
    ack = serialize_observation_save(obs)
    if affects_reason:
        ack["affects_reason"] = affects_reason
    if projects_created:
        ack["projects_created"] = projects_created
    if supersedes is not None:
        _apply_supersedes(ack, supersedes, str(obs["id"]), proj["workspace_id"])
    _attach_related(
        ack,
        embedding,
        str(obs["id"]),
        proj["workspace_id"],
        include_on_demand=obs.get("horizon") == repository.ON_DEMAND_HORIZON,
    )
    _attach_links(ack, obs["content"], obs.get("topic_key"), proj["workspace_id"])
    return json.dumps(ack, default=str)


@handle_errors
def search(
    path: str,
    user_id: str,
    machine: str,
    query: str,
    project: str | None = None,
    type: str | None = None,
    limit: int = 10,
    metadata: dict | None = None,
) -> str:
    _ensure()
    filters = _read_filters(type, metadata)
    proj = resolve_project(user_id, machine, path, project)
    results = repository.search_observations(
        **_search_scope(proj),
        **filters,
        query=query,
        limit=limit,
        workspace_id=proj["workspace_id"],
    )
    return json.dumps(serialize_observations(results), default=str)


@handle_errors
def search_for_prompt(
    path: str,
    user_id: str,
    machine: str,
    query: str,
    limit: int = repository.PROMPT_SEARCH_LIMIT,
) -> str:
    _ensure()
    query = query.strip()
    if not query:
        return json.dumps([])
    workspace = require_workspace(user_id, machine, path)
    root_project = (
        workspace_root_project(workspace)
        if is_at_workspace_root(workspace, path)
        else None
    )
    results = repository.search_observations_by_workspace(
        workspace["id"],
        query,
        limit,
        short_days=settings.short_horizon_days,
        root_project=root_project,
        **scoped_project_names(workspace, path),
    )
    return json.dumps(serialize_prompt_search(results), default=str)


DIGEST_MAX_STEPS = 5
_DIGEST_LINE_WIDTH = 120


def _relative_age(moment: datetime, now: datetime) -> str:
    delta = now - moment
    if delta.days >= 1:
        return f"{delta.days}d ago"
    hours = delta.seconds // 3600
    if hours >= 1:
        return f"{hours}h ago"
    return "just now"


def _clip(text: str, width: int = _DIGEST_LINE_WIDTH) -> str:
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    return text[: width - 1].rstrip() + "…"


_PLAIN_SECTION_RE = re.compile(
    r"^(?:\*\*)?"
    r"(goal|accomplished|next steps|relevant files|gotchas|notes|blockers|"
    r"pending|decisions|open questions)"
    r"(?:\*\*)?\s*:(?:\*\*)?\s*(.*)$",
    re.IGNORECASE,
)
_LIST_PREFIX_RE = re.compile(r"^(?:[-*•]+\s*|\d+[.)]\s+)")


def _summary_sections(summary: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in summary.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            current = (
                stripped.lstrip("#").strip().rstrip(":").strip("*").strip().lower()
            )
            sections.setdefault(current, [])
        elif match := _PLAIN_SECTION_RE.match(stripped):
            current = match.group(1).strip().lower()
            sections.setdefault(current, [])
            inline = match.group(2).strip()
            if inline:
                sections[current].append(_LIST_PREFIX_RE.sub("", inline).strip())
        elif current is not None:
            item = _LIST_PREFIX_RE.sub("", stripped).strip()
            if item:
                sections[current].append(item)
    return sections


@handle_errors
def digest_for_session_start(path: str, user_id: str, machine: str) -> str:
    """Open todos in scope plus the last session's pending next steps, each
    capped at DIGEST_MAX_STEPS.

    Backs the SessionStart digest hook: the model loads its context through
    memodi_context; this short todo list is shown to the USER at startup.
    An empty digest means "nothing to show" and the hook stays silent —
    including when the last summary carries no Next Steps section.
    """
    _ensure()
    workspace = require_workspace(user_id, machine, path)

    scope_ids = scoped_session_ids(workspace, path)
    if scope_ids is not None and not scope_ids:
        # No project here and none at the root: nothing is in scope. Falling
        # through would hand the whole workspace back and surface a sibling
        # repo's todo list in a folder that has never been worked in.
        return json.dumps({"digest": ""})

    project_scope = scoped_project_names(workspace, path)
    todos = repository.get_open_todos_by_workspace(
        workspace["id"], DIGEST_MAX_STEPS, **project_scope
    )
    last_session = repository.get_latest_session_summary(
        scope_ids, workspace_id=workspace["id"]
    )
    sections = _summary_sections((last_session or {}).get("summary") or "")
    steps = sections.get("next steps", [])[:DIGEST_MAX_STEPS]

    show_project = project_scope["project_names"] is None
    now = datetime.now(UTC)
    lines = []
    if todos:
        total_open = todos[0]["total_open"]
        lines.append(
            f"memodi — {workspace['name']} · open todos [{len(todos)} of {total_open}]"
        )
        lines.extend(
            _numbered(
                (_todo_line(todo, now, show_project=show_project) for todo in todos),
                _TODO_LINE_WIDTH,
            )
        )
    if steps:
        age = _relative_age(last_session["ended_at"], now)
        lines.append(f"memodi — {workspace['name']} · pending ({age})")
        lines.extend(_numbered(steps))
    return json.dumps({"digest": "\n".join(lines)})


def _numbered(items, width: int = _DIGEST_LINE_WIDTH) -> list[str]:
    return [f"  {i}. {_clip(item, width)}" for i, item in enumerate(items, start=1)]


_TODO_LINE_WIDTH = 240
_TODO_TITLE_WIDTH = 70


def _phase_text(row: dict) -> str | None:
    current, total = row.get("phase_current"), row.get("phase_total")
    if current is None and total is None:
        return None
    text = f"F-{current or 0}/{total}" if total else f"F-{current}"
    label = row.get("phase_label")
    return f"{text} ({label})" if label else text


def _holder(todo: dict) -> str:
    if todo.get("claimed_label"):
        return todo["claimed_label"]
    machine, _, session = todo["claimed_by"].rpartition("/")
    return f"{machine}/{session[:8]}" if machine else todo["claimed_by"][:8]


def _time_left(until: datetime, now: datetime) -> str:
    minutes = max(int((until - now).total_seconds() // 60), 0)
    hours, mins = divmod(minutes, 60)
    return f"{hours}h{mins:02d}m" if hours else f"{mins}m"


def _queued_duration(since: datetime, now: datetime) -> str:
    total_minutes = max(int((now - since).total_seconds() // 60), 0)
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, mins = divmod(rem_minutes, 60)
    if days:
        return f"{days}d{hours}h{mins:02d}m"
    if hours:
        return f"{hours}h{mins:02d}m"
    return f"{mins}m"


def _todo_line(todo: dict, now: datetime, show_project: bool = False) -> str:
    short_id = str(todo["id"])[:TODO_PREFIX_MIN]
    meta = []
    if show_project and todo.get("project"):
        meta.append(todo["project"])
    if todo.get("created_at"):
        meta.append(_queued_duration(todo["created_at"], now))
    prefix = f"[{short_id}] ({' · '.join(meta)})" if meta else f"[{short_id}]"
    parts = [f"{prefix} {_clip(todo['title'], _TODO_TITLE_WIDTH)}"]
    phase = _phase_text(todo)
    until = todo.get("claimed_until")
    if todo.get("claimed_by") and until and until > now:
        parts.append(f"in progress {phase}" if phase else "in progress")
        parts.append(f"{_holder(todo)}, {_time_left(until, now)} left")
    elif phase:
        parts.append(f"free, last progress {phase}")
    plan = todo.get("plan_ref")
    if not plan and todo.get("has_plan"):
        plan = plan_url(todo["id"])
    if plan:
        parts.append(f"plan: {plan}")
    return " · ".join(parts)


def plan_url(observation_id: object) -> str:
    if settings.public_url:
        return f"{settings.public_url.rstrip('/')}/o/{observation_id}"
    return f"memodi_get_observation {observation_id}"


@handle_errors
def find_consolidation_clusters(
    path: str,
    user_id: str,
    machine: str,
    min_age_days: int = 30,
    min_cluster_size: int = 3,
    similarity_threshold: float = 0.75,
    theme: str | None = None,
) -> str:
    """Mechanically detect clusters of similar, aged, live observations
    ripe for a compressed-logbook rollup.

    Read-only and deterministic: reuses the stored embeddings and the
    idx_obs_embedding index, never re-embeds. Returns evidence for the
    agent to vet — memodi recommends, it never writes anything itself.
    """
    _ensure()
    workspace = require_workspace(user_id, machine, path)
    clusters = repository.find_consolidation_clusters(
        workspace_id=workspace["id"],
        min_age_days=min_age_days,
        min_cluster_size=min_cluster_size,
        similarity_threshold=similarity_threshold,
        theme=theme,
    )
    return json.dumps({"clusters": serialize_clusters(clusters)}, default=str)


@handle_errors
def context(
    path: str,
    user_id: str,
    machine: str,
    project: str | None = None,
    limit: int = CONTEXT_LIMIT_PER_HORIZON,
) -> str:
    _ensure()
    proj = resolve_project(user_id, machine, path, project)
    last_session = repository.get_latest_session_summary(
        _session_scope(proj), workspace_id=proj["workspace_id"]
    )
    observations = repository.get_context_observations(
        workspace_id=proj["workspace_id"],
        limit=limit,
        short_days=settings.short_horizon_days,
        **_search_scope(proj),
    )
    pointers = serialize_context_observations(observations)
    for pointer, row in zip(pointers, observations, strict=True):
        if repository.plan_is_live(row, settings.plan_grace_days):
            pointer["plan_url"] = plan_url(row["id"])
    return json.dumps(
        {
            "last_session": serialize_session_summary(last_session)
            if last_session
            else None,
            "observations": pointers,
        },
        default=str,
    )


TODO_LIST_LIMIT = 50
RECENTLY_RESOLVED_DAYS = 7


def _todo_entry(row: dict, now: datetime) -> dict:
    entry = {
        "short_id": str(row["id"])[:TODO_PREFIX_MIN],
        "id": str(row["id"]),
        "title": row["title"],
        "type": row["type"],
        "workspace": row["workspace"],
        "project": row["project"],
        "topic_key": row.get("topic_key"),
        "created_at": row.get("created_at"),
        "queued_for": (
            _queued_duration(row["created_at"], now)
            if row.get("created_at") and not row.get("resolved_at")
            else None
        ),
        "phase": _phase_text(row),
        "plan": row.get("plan_ref")
        or (plan_url(row["id"]) if row["has_plan"] else None),
        "outcome": row.get("outcome"),
        "resolved_at": row.get("resolved_at"),
    }
    until = row.get("claimed_until")
    if row.get("claimed_by") and until and until > now:
        entry["held_by"] = _holder(row)
        entry["held_until"] = until
    return {k: v for k, v in entry.items() if v is not None}


@handle_errors
def list_todos(
    path: str,
    user_id: str,
    machine: str,
    all_workspaces: bool = False,
    limit: int = TODO_LIST_LIMIT,
) -> str:
    _ensure()
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if all_workspaces is True:
        scope: dict = {}
    else:
        workspace = require_workspace(user_id, machine, path)
        scope = {
            "workspace_id": workspace["id"],
            **scoped_project_names(workspace, path),
        }
    now = datetime.now(UTC)
    open_rows = repository.get_todos_for_owner(user_id, limit, **scope)
    done_rows = repository.get_todos_for_owner(
        user_id, limit, resolved_within_days=RECENTLY_RESOLVED_DAYS, **scope
    )
    return json.dumps(
        {
            "scope": "all_workspaces" if all_workspaces is True else "workspace",
            "open": [_todo_entry(r, now) for r in open_rows],
            "recently_resolved": [_todo_entry(r, now) for r in done_rows],
        },
        default=str,
    )


@handle_errors
def list_observations(
    path: str,
    user_id: str,
    machine: str,
    project: str | None = None,
    type: str | None = None,
    horizon: str | None = None,
    metadata: dict | None = None,
    limit: int = 50,
    offset: int = 0,
) -> str:
    _ensure()
    filters = _read_filters(type, metadata, horizon)
    if not 1 <= limit <= MAX_LIST_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
    if offset < 0:
        raise ValueError("offset must be 0 or greater")
    proj = resolve_project(user_id, machine, path, project)
    rows = repository.list_observations(
        **_search_scope(proj),
        **filters,
        horizon=horizon or None,
        workspace_id=proj["workspace_id"],
        limit=limit + 1,
        offset=offset,
    )
    has_more = len(rows) > limit
    listing: dict = {
        "observations": serialize_observations(rows[:limit]),
        "has_more": has_more,
    }
    if has_more:
        listing["next_offset"] = offset + limit
    return json.dumps(listing, default=str)


@handle_errors
def update_metadata(
    path: str,
    user_id: str,
    machine: str,
    observation_id: str,
    set: dict | None = None,
    unset: list[str] | None = None,
    increment: dict | None = None,
) -> str:
    _ensure()
    obs_id = _observation_id(observation_id)
    if obs_id is None:
        raise ValueError(INVALID_OBSERVATION_ID)
    to_set, to_unset, to_increment = _metadata_changes(set, unset, increment)
    workspace = require_workspace(user_id, machine, path)
    updated = repository.update_observation_metadata(
        obs_id, workspace["id"], to_set, to_unset, to_increment
    )
    if updated is None:
        return json.dumps(
            {
                "updated": False,
                "error": _metadata_refusal(
                    obs_id, observation_id, workspace["id"], to_increment
                ),
            },
            default=str,
        )
    return json.dumps({"updated": True, **updated}, default=str)


def _metadata_refusal(
    obs_id: str, given_id: str, workspace_id: str, increments: dict[str, int]
) -> str:
    current = repository.get_observation(obs_id, workspace_id=workspace_id)
    rollback()
    if current is None:
        return f"Observation '{given_id}' not found"
    if current.get("superseded_by"):
        return (
            f"Observation '{given_id}' was superseded by "
            f"{current['superseded_by']}; update that one instead"
        )
    stored = current.get("metadata") or {}
    not_numbers = [
        key
        for key in increments
        if key in stored
        and (isinstance(stored[key], bool) or not isinstance(stored[key], int | float))
    ]
    if not_numbers:
        keys = ", ".join(not_numbers)
        return f"cannot increment {keys}: the stored value is not a number"
    return f"Observation '{given_id}' changed while it was being updated; retry"


@handle_errors
def get_observation(path: str, user_id: str, machine: str, observation_id: str) -> str:
    _ensure()
    obs_id = _observation_id(observation_id)
    if obs_id is None:
        raise ValueError(INVALID_OBSERVATION_ID)
    workspace = require_workspace(user_id, machine, path)
    obs = repository.get_observation(obs_id, workspace_id=workspace["id"])
    if obs is None:
        return json.dumps({"error": f"Observation '{observation_id}' not found"})
    payload = serialize_observation(obs)
    if repository.plan_is_live(obs, settings.plan_grace_days):
        payload["plan_md"] = obs["plan_md"]
    return json.dumps(payload, default=str)


TODO_PREFIX_MIN = 4
_HEX_PREFIX = re.compile(r"^[0-9a-f]{4,32}$")
MAX_PLAN_REF = 1000
MAX_PHASE_LABEL = 80
MAX_OUTCOME = 2000
MAX_SESSION_ID = 128
MAX_HOLDER_LABEL = 80
MAX_CLAIM_MINUTES = 24 * 60
MAX_PLAN_MD = 64 * 1024


def _todo_id(value: object, workspace_id: str) -> str | None:
    full = _observation_id(value)
    if full is not None:
        return full
    prefix = str(value or "").strip().lower()
    if not _HEX_PREFIX.match(prefix):
        raise ValueError(
            f"{INVALID_OBSERVATION_ID}: pass the full id or at least "
            f"{TODO_PREFIX_MIN} hex characters of it"
        )
    matches = repository.find_todo_ids_by_prefix(prefix, workspace_id)
    rollback()
    if len(matches) > 1:
        raise ValueError(
            f"id prefix '{prefix}' matches more than one todo; pass more characters"
        )
    return matches[0] if matches else None


def _owner(machine: str, client_session_id: str) -> str:
    session = (client_session_id or "").strip()
    if not session or len(session) > MAX_SESSION_ID:
        raise ValueError(
            f"client_session_id is required (at most {MAX_SESSION_ID} characters)"
        )
    return f"{machine}/{session}"


def _phase(name: str, value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a whole number of 1 or more")
    return value


def _text(name: str, value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text or len(text) > limit:
        raise ValueError(f"{name} must be 1 to {limit} characters")
    return text


def _lease(minutes: int | None) -> int:
    if minutes is None:
        return settings.todo_claim_minutes
    if (
        isinstance(minutes, bool)
        or not isinstance(minutes, int)
        or not 1 <= minutes <= MAX_CLAIM_MINUTES
    ):
        raise ValueError(f"lease_minutes must be between 1 and {MAX_CLAIM_MINUTES}")
    return minutes


def _todo_view(row: dict) -> dict:
    view = {
        "id": str(row["id"]),
        "title": row["title"],
        "claimed_by": row.get("claimed_by"),
        "claimed_label": row.get("claimed_label"),
        "claimed_until": row.get("claimed_until"),
        "plan_ref": row.get("plan_ref"),
        "phase_current": row.get("phase_current"),
        "phase_total": row.get("phase_total"),
        "phase_label": row.get("phase_label"),
        "plan_url": plan_url(row["id"]) if row.get("has_plan") else None,
    }
    return {k: v for k, v in view.items() if v is not None}


def _todo_refusal(key: str, obs_id: str | None, workspace_id: str) -> str:
    state = repository.get_todo_state(obs_id, workspace_id) if obs_id else None
    rollback()
    if state is None or state["resolved_at"] is not None:
        return json.dumps(
            {key: False, "reason": "not_found", "error": "No open todo with that id"}
        )
    if state["claim_active"]:
        return json.dumps(
            {
                key: False,
                "reason": "held_by_another",
                "claimed_by": state["claimed_by"],
                "claimed_label": state["claimed_label"],
                "claimed_until": state["claimed_until"],
            },
            default=str,
        )
    return json.dumps({key: False, "reason": "not_holder"})


@handle_errors
def claim_todo(
    path: str,
    user_id: str,
    machine: str,
    observation_id: str,
    client_session_id: str,
    holder_label: str | None = None,
    lease_minutes: int | None = None,
    plan_ref: str | None = None,
    phase_total: int | None = None,
) -> str:
    _ensure()
    owner = _owner(machine, client_session_id)
    holder_label = _text("holder_label", holder_label, MAX_HOLDER_LABEL)
    lease = _lease(lease_minutes)
    plan_ref = _text("plan_ref", plan_ref, MAX_PLAN_REF)
    phase_total = _phase("phase_total", phase_total)
    workspace = require_workspace(user_id, machine, path)
    obs_id = _todo_id(observation_id, workspace["id"])
    repository.purge_expired_plans(settings.plan_grace_days)
    row = (
        repository.claim_todo(
            obs_id,
            workspace["id"],
            owner,
            lease,
            label=holder_label,
            plan_ref=plan_ref,
            phase_total=phase_total,
        )
        if obs_id
        else None
    )
    if row is None:
        return _todo_refusal("claimed", obs_id, workspace["id"])
    return json.dumps({"claimed": True, **_todo_view(row)}, default=str)


@handle_errors
def todo_progress(
    path: str,
    user_id: str,
    machine: str,
    observation_id: str,
    client_session_id: str,
    phase_current: int | None = None,
    phase_total: int | None = None,
    phase_label: str | None = None,
    plan_ref: str | None = None,
    plan_md: str | None = None,
) -> str:
    _ensure()
    owner = _owner(machine, client_session_id)
    phase_current = _phase("phase_current", phase_current)
    phase_total = _phase("phase_total", phase_total)
    phase_label = _text("phase_label", phase_label, MAX_PHASE_LABEL)
    plan_ref = _text("plan_ref", plan_ref, MAX_PLAN_REF)
    plan_md = _text("plan_md", plan_md, MAX_PLAN_MD)
    workspace = require_workspace(user_id, machine, path)
    obs_id = _todo_id(observation_id, workspace["id"])
    row = (
        repository.update_todo_progress(
            obs_id,
            workspace["id"],
            owner,
            settings.todo_claim_minutes,
            phase_current=phase_current,
            phase_total=phase_total,
            phase_label=phase_label,
            plan_ref=plan_ref,
            plan_md=plan_md,
        )
        if obs_id
        else None
    )
    if row is None:
        return _todo_refusal("updated", obs_id, workspace["id"])
    return json.dumps({"updated": True, **_todo_view(row)}, default=str)


@handle_errors
def release_todo(
    path: str, user_id: str, machine: str, observation_id: str, client_session_id: str
) -> str:
    _ensure()
    owner = _owner(machine, client_session_id)
    workspace = require_workspace(user_id, machine, path)
    obs_id = _todo_id(observation_id, workspace["id"])
    row = repository.release_todo(obs_id, workspace["id"], owner) if obs_id else None
    if row is None:
        return _todo_refusal("released", obs_id, workspace["id"])
    return json.dumps({"released": True, **_todo_view(row)}, default=str)


@handle_errors
def resolve_todo(
    path: str,
    user_id: str,
    machine: str,
    observation_id: str,
    outcome: str | None = None,
) -> str:
    _ensure()
    outcome = _text("outcome", outcome, MAX_OUTCOME)
    workspace = require_workspace(user_id, machine, path)
    obs_id = _todo_id(observation_id, workspace["id"])
    resolved = (
        repository.resolve_todo(obs_id, workspace["id"], outcome=outcome)
        if obs_id
        else None
    )
    repository.purge_expired_plans(settings.plan_grace_days)
    if resolved is None:
        return json.dumps(
            {
                "resolved": False,
                "error": f"No todo '{observation_id}' found in this workspace",
            }
        )
    had_plan = resolved.pop("had_plan", False)
    ack = {"resolved": True, **resolved}
    if had_plan:
        ack["plan_deleted_after"] = resolved["resolved_at"] + timedelta(
            days=settings.plan_grace_days
        )
        if not resolved.get("outcome"):
            ack["warning"] = (
                "This todo had a plan, which will be deleted. Save the results "
                "and conclusions as observations now, then resolve again with "
                "an outcome pointing to them."
            )
    return json.dumps(ack, default=str)


@handle_errors
def reopen_todo(path: str, user_id: str, machine: str, observation_id: str) -> str:
    _ensure()
    workspace = require_workspace(user_id, machine, path)
    obs_id = _todo_id(observation_id, workspace["id"])
    reopened = repository.reopen_todo(obs_id, workspace["id"]) if obs_id else None
    if reopened is None:
        return json.dumps(
            {
                "reopened": False,
                "error": f"No todo '{observation_id}' found in this workspace",
            }
        )
    return json.dumps({"reopened": True, **reopened}, default=str)


@handle_errors
def delete(path: str, user_id: str, machine: str, observation_id: str) -> str:
    _ensure()
    obs_id = _observation_id(observation_id)
    if obs_id is None:
        return json.dumps({"deleted": False, "error": INVALID_OBSERVATION_ID})
    workspace = require_workspace(user_id, machine, path)
    result = repository.delete_observation(obs_id, workspace["id"])
    if not result["found"]:
        return json.dumps(
            {"deleted": False, "error": f"Observation '{observation_id}' not found"}
        )
    return json.dumps(
        {
            "deleted": True,
            "id": result["id"],
            "title": result["title"],
            "already_deleted": result["already_deleted"],
            "resurfaced": result["resurfaced"],
        },
        default=str,
    )


@handle_errors
def list_projects(user_id: str) -> str:
    _ensure()
    results = repository.list_projects(owner_user_id=user_id)
    return json.dumps(results, default=str)


@handle_errors
def search_global(
    user_id: str, query: str, type: str | None = None, limit: int = 10
) -> str:
    _ensure()
    type = _read_filters(type)["type"]
    results = repository.search_observations_global(
        query=query, owner_user_id=user_id, type=type, limit=limit
    )
    return json.dumps(serialize_observations(results), default=str)


@handle_errors
def list_workspaces(user_id: str) -> str:
    _ensure()
    results = repository.list_workspaces(owner_user_id=user_id)
    return json.dumps(results, default=str)


@handle_errors
def workspace_start(path: str, workspace: str, user_id: str, machine: str) -> str:
    _ensure()
    result = repository.workspace_start(user_id, machine, path, workspace)
    return json.dumps(result, default=str)


@handle_errors
def list_paths(user_id: str) -> str:
    _ensure()
    return json.dumps(repository.list_workspace_paths(user_id), default=str)


@handle_errors
def workspace_repoint(path: str, workspace: str, user_id: str, machine: str) -> str:
    _ensure()
    result = repository.workspace_repoint(user_id, machine, path, workspace)
    return json.dumps(result, default=str)


@handle_errors
def workspace_forget(path: str, user_id: str, machine: str) -> str:
    _ensure()
    result = repository.workspace_forget(user_id, machine, path)
    if result is None:
        return json.dumps(
            {
                "forgotten": False,
                "error": f"'{path}' is not registered on machine '{machine}'",
            }
        )
    return json.dumps({"forgotten": True, **result}, default=str)


@handle_errors
def set_coordinator(path: str, user_id: str, machine: str, enabled: bool = True) -> str:
    _ensure()
    proj = resolve_project(user_id, machine, path, None)
    if proj["at_workspace_root"]:
        raise ValueError(
            f"'{path}' is a registered workspace root, which already reads every "
            "project; run this from the coordinator's own folder"
        )
    updated = repository.set_project_coordinator(proj["id"], enabled)
    return json.dumps(
        {
            "project": updated["name"],
            "coordinator": bool(updated["metadata"]["coordinator"]),
        }
    )


@handle_errors
def merge_projects(
    source_project_id: str,
    target_project_id: str,
    user_id: str,
    dry_run: bool = True,
) -> str:
    _ensure()

    source_owner = repository.get_project_owner(source_project_id)
    if source_owner is None or str(source_owner) != str(user_id):
        raise ValueError(
            f"Source project '{source_project_id}' not found or not owned by caller"
        )
    target_owner = repository.get_project_owner(target_project_id)
    if target_owner is None or str(target_owner) != str(user_id):
        raise ValueError(
            f"Target project '{target_project_id}' not found or not owned by caller"
        )

    if dry_run:
        would_move = repository.count_project_resources(source_project_id)
        collisions = repository.topic_key_collisions(
            source_project_id, target_project_id
        )
        return json.dumps(
            {
                "dry_run": True,
                "source_project_id": source_project_id,
                "target_project_id": target_project_id,
                "would_move": would_move,
                "topic_key_collisions": sorted({c["topic_key"] for c in collisions}),
                "would_hide": serialize_merge_collisions(collisions),
            },
            default=str,
        )

    result = repository.merge_projects(source_project_id, target_project_id)
    result["dry_run"] = False
    return json.dumps(result, default=str)


@handle_errors
def delete_workspace(workspace: str, user_id: str) -> str:
    _ensure()
    deleted = repository.delete_workspace(workspace, user_id)
    if deleted:
        return json.dumps({"deleted": True, "workspace": workspace})
    return json.dumps({"deleted": False, "error": f"Workspace '{workspace}' not found"})


@handle_errors
def rename_workspace(old_name: str, new_name: str, user_id: str) -> str:
    _ensure()
    result = repository.rename_workspace(old_name, new_name, user_id)
    if result:
        return json.dumps(result, default=str)
    return json.dumps({"error": f"Workspace '{old_name}' not found"})


@handle_errors
def search_similar(
    path: str,
    user_id: str,
    machine: str,
    query: str,
    project: str | None = None,
    limit: int = 10,
    type: str | None = None,
    metadata: dict | None = None,
) -> str:
    _ensure()
    from memodi.embeddings import generate_embedding

    filters = _read_filters(type, metadata)
    proj = resolve_project(user_id, machine, path, project)
    embedding = generate_embedding(query)
    results = repository.search_similar(
        **_search_scope(proj),
        **filters,
        embedding=embedding,
        limit=limit,
        workspace_id=proj["workspace_id"],
    )
    return json.dumps(serialize_observations(results), default=str)


@handle_errors
def search_hybrid(
    path: str,
    user_id: str,
    machine: str,
    query: str,
    project: str | None = None,
    limit: int = 10,
    type: str | None = None,
    metadata: dict | None = None,
) -> str:
    _ensure()
    from memodi.embeddings import generate_embedding

    filters = _read_filters(type, metadata)
    proj = resolve_project(user_id, machine, path, project)
    embedding = generate_embedding(query)
    results = repository.search_hybrid(
        **_search_scope(proj),
        **filters,
        query=query,
        embedding=embedding,
        limit=limit,
        workspace_id=proj["workspace_id"],
    )
    return json.dumps(serialize_observations(results), default=str)


@handle_errors
def purge_workspace(
    workspace: str,
    user_id: str,
    mode: str = "medium",
    purge_graph: bool = False,
    dry_run: bool = True,
) -> str:
    """Wipe workspace data for dev loops (e.g. re-importing .md files).

    mode='medium': observations, workflows, workflow_transitions, sessions.
        Projects, workspace, and workspace_paths are preserved — you can
        re-import into the same structure.
    mode='hard': medium + projects + workspace + workspace_paths. The
        workspace ceases to exist.

    purge_graph: if True, ALSO wipes the ENTIRE knowledge graph (global,
        not scoped to this workspace). Only enable if you know the graph
        only holds data for this workspace, or if you are performing a
        total reset.

    dry_run (default True): returns counts of what WOULD be deleted
        without touching anything. Set False to execute.
    """
    _ensure()

    if mode not in ("medium", "hard"):
        return json.dumps(
            {"error": "mode must be 'medium' or 'hard'"},
        )

    counts = repository.count_workspace_resources(workspace, user_id)
    if counts is None:
        return json.dumps(
            {"error": f"Workspace '{workspace}' not found"},
        )

    graph_counts = None
    if purge_graph:
        from memodi.database.graph import ensure_graph

        ensure_graph()
        graph_counts = graph_repository.count_all_graph_resources()

    if dry_run:
        would_delete = {
            "observations": counts["observations"],
            "workflows": counts["workflows"],
            "workflow_transitions": counts["workflow_transitions"],
            "sessions": counts["sessions"],
        }
        would_preserve = {
            "workspace": workspace,
            "projects": counts["project_names"],
            "workspace_paths": counts["workspace_paths"],
        }
        if mode == "hard":
            would_delete["projects"] = counts["projects"]
            would_delete["workspace_paths"] = counts["workspace_paths"]
            would_delete["workspace"] = True
            would_preserve = {}
        if graph_counts is not None:
            would_delete["graph_nodes"] = graph_counts["nodes"]
            would_delete["graph_edges"] = graph_counts["edges"]
        return json.dumps(
            {
                "dry_run": True,
                "mode": mode,
                "purge_graph": purge_graph,
                "workspace": workspace,
                "would_delete": would_delete,
                "would_preserve": would_preserve,
            }
        )

    result = repository.purge_workspace_data(workspace, user_id, mode=mode)

    if purge_graph:
        graph_result = graph_repository.purge_all_graph()
        result["graph_nodes_deleted"] = graph_result["nodes_deleted"]
        result["graph_edges_deleted"] = graph_result["edges_deleted"]
    result["dry_run"] = False
    return json.dumps(result, default=str)


@handle_errors
def backfill_embeddings(
    path: str, user_id: str, machine: str, project: str | None = None
) -> str:
    _ensure()
    from memodi.embeddings import generate_embedding

    proj = resolve_project(user_id, machine, path, project)
    observations = repository.get_observations_without_embedding(proj["id"])
    count = 0
    for obs in observations:
        embedding = generate_embedding(f"{obs['title']} {obs['content']}")
        repository.update_observation_embedding(obs["id"], embedding)
        count += 1
    return json.dumps({"backfilled": count, "project": proj["name"]})


@handle_errors
def backfill_links(
    path: str, user_id: str, machine: str, project: str | None = None
) -> str:
    """Catch up LINKS_TO edges for observations saved before this feature
    existed. Idempotent: re-running costs one read per row via
    sync_topic_links's diffing, so a second run reports edges_created: 0.

    A row whose sync fails is counted in `failed` and skipped instead of
    aborting the scan: this walks a whole project's history, so one
    poisoned row must not cost the operator every other row's edges — and
    the rollback that isolates it also keeps the next row from running
    inside an aborted transaction.
    """
    _ensure()
    proj = resolve_project(user_id, machine, path, project)
    observations = repository.get_observations_with_wiki_links(proj["id"])
    scanned = 0
    failed = 0
    edges_created = 0
    edges_invalidated = 0
    for obs in observations:
        topic_key = obs["topic_key"]
        if not graph_repository.TOPIC_LINK_KEY_RE.match(topic_key):
            continue
        links, _skipped_invalid = parse_links(obs["content"], topic_key)
        try:
            result = graph_repository.sync_topic_links(
                proj["workspace_id"], topic_key, links
            )
        except Exception:
            rollback()
            failed += 1
            continue
        scanned += 1
        edges_created += len(result["created"])
        edges_invalidated += len(result["invalidated"])
    rollback()
    return json.dumps(
        {
            "scanned": scanned,
            "failed": failed,
            "edges_created": edges_created,
            "edges_invalidated": edges_invalidated,
            "project": proj["name"],
        }
    )
