import json
import uuid

import pytest

from memodi.database.connection import ensure_schema, get_connection
from memodi.server import CORE_TOOLS, _list_tools_with_deferred
from memodi.tools.memory import (
    delete,
    list_observations,
    save,
    search,
    search_global,
    search_hybrid,
    search_similar,
)


@pytest.fixture(autouse=True)
def _schema():
    ensure_schema()


@pytest.fixture
def repo(registered_workspace):
    name = f"test-filters-{uuid.uuid4()}"
    return {
        **registered_workspace,
        "name": name,
        "path": f"{registered_workspace['root']}/{name}",
    }


def _caller(ws: dict) -> dict:
    return {"user_id": ws["user_id"], "machine": ws["machine"]}


def _save(ws: dict, title: str, type: str = "rule", path=None, **extra) -> dict:
    return json.loads(
        save(
            path=path or ws["path"],
            title=title,
            content=f"{title} about the potoroo archive {uuid.uuid4()}",
            type=type,
            **_caller(ws),
            **extra,
        )
    )


def _titles(rows: list[dict]) -> list[str]:
    return [r["title"] for r in rows]


def _list(ws: dict, path=None, **filters) -> dict:
    return json.loads(
        list_observations(path=path or ws["path"], **_caller(ws), **filters)
    )


def _set_updated_at(observation_id: str, days_ago: int) -> None:
    conn = get_connection()
    if conn.info.transaction_status != 0:
        conn.rollback()
    conn.execute(
        "UPDATE observations SET updated_at = now() - make_interval(days => %s)"
        " WHERE id = %s",
        (days_ago, observation_id),
    )
    conn.commit()


SEARCHES = [search, search_hybrid, search_similar]


@pytest.mark.parametrize("tool", SEARCHES)
def test_type_filter_unlocks_on_demand_in_every_search(repo, tool):
    _save(repo, "Potoroo archive rule")
    _save(repo, "Potoroo archive convention", type="pattern")

    rows = json.loads(
        tool(path=repo["path"], query="potoroo archive", type="rule", **_caller(repo))
    )

    assert _titles(rows) == ["Potoroo archive rule"]


@pytest.mark.parametrize("tool", SEARCHES)
def test_metadata_filter_keeps_only_matching_observations(repo, tool):
    _save(repo, "Potoroo active rule", metadata={"status": "active"})
    _save(repo, "Potoroo proposed rule", metadata={"status": "proposed"})
    _save(repo, "Potoroo bare rule")

    rows = json.loads(
        tool(
            path=repo["path"],
            query="potoroo rule",
            type="rule",
            metadata={"status": "active"},
            **_caller(repo),
        )
    )

    assert _titles(rows) == ["Potoroo active rule"]


@pytest.mark.parametrize("tool", SEARCHES)
def test_metadata_filter_alone_does_not_unlock_on_demand(repo, tool):
    _save(repo, "Potoroo active rule", metadata={"status": "active"})
    _save(repo, "Potoroo active note", type="pattern", metadata={"status": "active"})

    rows = json.loads(
        tool(
            path=repo["path"],
            query="potoroo active",
            metadata={"status": "active"},
            **_caller(repo),
        )
    )

    assert _titles(rows) == ["Potoroo active note"]


def test_metadata_filter_matches_nested_values_and_several_keys(repo):
    _save(
        repo,
        "Potoroo sourced rule",
        metadata={"status": "active", "source": {"author": "ana", "mr": 7}},
    )
    _save(
        repo,
        "Potoroo other rule",
        metadata={"status": "active", "source": {"author": "bo", "mr": 8}},
    )

    rows = json.loads(
        search_hybrid(
            path=repo["path"],
            query="potoroo rule",
            type="rule",
            metadata={"status": "active", "source": {"author": "ana"}},
            **_caller(repo),
        )
    )

    assert _titles(rows) == ["Potoroo sourced rule"]


@pytest.mark.parametrize("tool", SEARCHES)
def test_an_unknown_type_is_rejected_instead_of_returning_nothing(repo, tool):
    ack = json.loads(
        tool(path=repo["path"], query="potoroo", type="rules", **_caller(repo))
    )

    assert ack["type"] == "validation"
    assert "type must be one of" in ack["error"]


def test_global_search_rejects_an_unknown_type(repo):
    ack = json.loads(search_global(repo["user_id"], "potoroo", type="rules"))

    assert ack["type"] == "validation"


def test_metadata_filter_must_be_an_object(repo):
    ack = json.loads(
        search_hybrid(
            path=repo["path"], query="potoroo", metadata="active", **_caller(repo)
        )
    )

    assert ack["type"] == "validation"


def test_list_returns_every_match_with_content_newest_update_first(repo):
    old = _save(repo, "Older rule", metadata={"status": "active"})
    new = _save(repo, "Newer rule", metadata={"status": "active"})
    _save(repo, "Proposed rule", metadata={"status": "proposed"})
    _set_updated_at(old["id"], days_ago=3)
    _set_updated_at(new["id"], days_ago=1)

    listing = _list(repo, type="rule", metadata={"status": "active"})

    assert _titles(listing["observations"]) == ["Newer rule", "Older rule"]
    assert listing["has_more"] is False
    assert "next_offset" not in listing
    assert "potoroo archive" in listing["observations"][0]["content"]
    assert listing["observations"][0]["metadata"] == {"status": "active"}


def test_list_without_filters_leaves_on_demand_out(repo):
    _save(repo, "Listed rule")
    _save(repo, "Listed convention", type="pattern")

    assert _titles(_list(repo)["observations"]) == ["Listed convention"]


def test_list_by_horizon_reaches_on_demand_of_any_type(repo):
    _save(repo, "Listed rule")
    _save(repo, "Shelved decision", type="decision", horizon="on_demand")
    _save(repo, "Live decision", type="decision")

    by_horizon = _list(repo, horizon="on_demand")["observations"]
    by_both = _list(repo, horizon="on_demand", type="decision")["observations"]

    assert set(_titles(by_horizon)) == {"Listed rule", "Shelved decision"}
    assert _titles(by_both) == ["Shelved decision"]


def test_list_pages_through_results(repo):
    for i in range(5):
        obs = _save(repo, f"Paged rule {i}")
        _set_updated_at(obs["id"], days_ago=i + 1)

    first = _list(repo, type="rule", limit=2)
    second = _list(repo, type="rule", limit=2, offset=first["next_offset"])
    last = _list(repo, type="rule", limit=2, offset=second["next_offset"])

    assert _titles(first["observations"]) == ["Paged rule 0", "Paged rule 1"]
    assert first["has_more"] is True
    assert _titles(second["observations"]) == ["Paged rule 2", "Paged rule 3"]
    assert _titles(last["observations"]) == ["Paged rule 4"]
    assert last["has_more"] is False


@pytest.mark.parametrize(
    "filters",
    [
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"type": "rules"},
        {"horizon": "forever"},
        {"metadata": ["status"]},
    ],
)
def test_list_rejects_invalid_arguments(repo, filters):
    assert _list(repo, **filters)["type"] == "validation"


def test_list_leaves_out_deleted_and_superseded(repo):
    doomed = _save(repo, "Deleted rule")
    replaced = _save(repo, "Replaced rule")
    _save(repo, "Replacement rule", supersedes=replaced["id"])
    delete(path=repo["path"], observation_id=doomed["id"], **_caller(repo))

    assert _titles(_list(repo, type="rule")["observations"]) == ["Replacement rule"]


def test_list_follows_the_same_scope_as_search(registered_workspace):
    root = registered_workspace["root"]
    own = f"test-own-{uuid.uuid4()}"
    sibling = f"test-sibling-{uuid.uuid4()}"
    _save(registered_workspace, "Own rule", path=f"{root}/{own}")
    _save(registered_workspace, "Sibling rule", path=f"{root}/{sibling}")
    _save(
        registered_workspace,
        "Shared rule",
        path=f"{root}/{sibling}",
        affects=[own],
    )
    _save(registered_workspace, "Workspace rule", path=root)

    from_repo = _list(registered_workspace, path=f"{root}/{own}", type="rule")
    from_root = _list(registered_workspace, path=root, type="rule")

    assert set(_titles(from_repo["observations"])) == {
        "Own rule",
        "Shared rule",
        "Workspace rule",
    }
    assert set(_titles(from_root["observations"])) == {
        "Own rule",
        "Sibling rule",
        "Shared rule",
        "Workspace rule",
    }


@pytest.mark.asyncio
async def test_new_tools_are_deferred_and_expose_their_parameters():
    tools = {tool.name: tool for tool in await _list_tools_with_deferred()}

    update = tools["memodi_update_metadata"].inputSchema["properties"]
    listing = tools["memodi_list_observations"].inputSchema["properties"]
    hybrid = tools["memodi_search_hybrid"].inputSchema["properties"]

    assert {"memodi_update_metadata", "memodi_list_observations"}.isdisjoint(CORE_TOOLS)
    assert {"path", "observation_id", "set", "unset", "increment"} <= set(update)
    assert {"path", "type", "horizon", "metadata", "limit", "offset"} <= set(listing)
    assert {"type", "metadata"} <= set(hybrid)
