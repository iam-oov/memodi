import json
import uuid

import pytest

from memodi.database import repository
from memodi.database.connection import ensure_schema, get_connection
from memodi.tools.memory import (
    context,
    find_consolidation_clusters,
    get_observation,
    list_observations,
    save,
    search,
    search_for_prompt,
    search_global,
    search_hybrid,
    search_similar,
)

RACE_ORIGINAL = (
    "The deploy pipeline fails when two GitHub Actions runs race "
    "for the same git ref lock"
)
RACE_REWORDED = (
    "Concurrent deploys can race for the git ref lock causing pipeline failures"
)


@pytest.fixture(autouse=True)
def _schema():
    ensure_schema()


@pytest.fixture
def repo(registered_workspace):
    name = f"test-on-demand-{uuid.uuid4()}"
    return {
        **registered_workspace,
        "name": name,
        "path": f"{registered_workspace['root']}/{name}",
    }


def _caller(ws: dict) -> dict:
    return {"user_id": ws["user_id"], "machine": ws["machine"]}


def _save(ws: dict, title: str, type: str = "rule", content=None, **extra) -> dict:
    return json.loads(
        save(
            path=ws["path"],
            title=title,
            content=content or f"{title} about the quokka registry {uuid.uuid4()}",
            type=type,
            **_caller(ws),
            **extra,
        )
    )


def _titles(rows: list[dict]) -> list[str]:
    return [r["title"] for r in rows]


def _context_titles(ws: dict, path=None) -> list[str]:
    loaded = json.loads(context(path=path or ws["path"], **_caller(ws)))
    return _titles(loaded["observations"])


def _backdate(observation_id: str, days: int) -> None:
    conn = get_connection()
    if conn.info.transaction_status != 0:
        conn.rollback()
    conn.execute(
        "UPDATE observations SET created_at = now() - make_interval(days => %s)"
        " WHERE id = %s",
        (days, observation_id),
    )
    conn.commit()


def test_rule_type_defaults_to_on_demand(repo):
    assert _save(repo, "Raw SQL is fine in migrations")["horizon"] == "on_demand"


def test_any_type_can_be_shelved_on_demand(repo):
    ack = _save(repo, "Shelved decision", type="decision", horizon="on_demand")

    assert ack["horizon"] == "on_demand"


def test_upsert_keeps_on_demand_unless_a_horizon_is_passed(repo):
    _save(repo, "Evolving rule", topic_key="test/on-demand-evolving")

    kept = _save(repo, "Evolving rule v2", topic_key="test/on-demand-evolving")

    assert kept["horizon"] == "on_demand"


def test_on_demand_never_loads_in_context(repo):
    _save(repo, "Quokka registry rule")
    _save(repo, "Quokka registry convention", type="pattern")

    child_titles = _context_titles(repo)
    root_titles = _context_titles(repo, path=repo["root"])

    assert "Quokka registry convention" in child_titles
    assert "Quokka registry rule" not in child_titles
    assert "Quokka registry rule" not in root_titles


def test_a_rule_saved_with_another_horizon_loads_like_any_note(repo):
    _save(repo, "Rule pinned in front of sessions", horizon="long")

    assert "Rule pinned in front of sessions" in _context_titles(repo)


def test_on_demand_is_not_suggested_on_a_prompt(repo):
    _save(repo, "Quokka registry rule")
    _save(repo, "Quokka registry convention", type="pattern")

    rows = json.loads(
        search_for_prompt(path=repo["path"], query="quokka registry", **_caller(repo))
    )

    assert _titles(rows) == ["Quokka registry convention"]


def test_on_demand_stays_out_of_hybrid_and_semantic_search(repo):
    _save(repo, "Quokka registry rule")
    _save(repo, "Quokka registry convention", type="pattern")

    hybrid = json.loads(
        search_hybrid(path=repo["path"], query="quokka registry", **_caller(repo))
    )
    similar = json.loads(
        search_similar(path=repo["path"], query="quokka registry", **_caller(repo))
    )

    assert _titles(hybrid) == ["Quokka registry convention"]
    assert _titles(similar) == ["Quokka registry convention"]


def test_keyword_search_returns_on_demand_only_when_type_is_passed(repo):
    _save(repo, "Quokka registry rule")
    _save(repo, "Quokka registry convention", type="pattern")

    plain = json.loads(
        search(path=repo["path"], query="quokka registry", **_caller(repo))
    )
    asked = json.loads(
        search(path=repo["path"], query="quokka registry", type="rule", **_caller(repo))
    )

    assert _titles(plain) == ["Quokka registry convention"]
    assert _titles(asked) == ["Quokka registry rule"]


def test_global_search_returns_on_demand_only_when_type_is_passed(repo):
    marker = f"numbat{uuid.uuid4().hex}"
    _save(repo, "Global rule", content=f"{marker} rule body")
    _save(repo, "Global convention", type="pattern", content=f"{marker} convention")

    plain = json.loads(search_global(repo["user_id"], marker))
    asked = json.loads(search_global(repo["user_id"], marker, type="rule"))

    assert _titles(plain) == ["Global convention"]
    assert _titles(asked) == ["Global rule"]


def test_on_demand_is_not_offered_as_related_to_an_ordinary_save(repo):
    rule = _save(repo, "Deploy race rule", content=RACE_ORIGINAL)

    ack = _save(repo, "Deploy race note", type="bugfix", content=RACE_REWORDED)

    assert rule["id"] not in [r["id"] for r in ack.get("related", [])]


def test_an_on_demand_save_sees_similar_on_demand_and_ordinary_notes(repo):
    rule = _save(repo, "Deploy race rule", content=RACE_ORIGINAL)
    note = _save(repo, "Deploy race note", type="bugfix", content=RACE_REWORDED)

    ack = _save(
        repo,
        "Deploy race rule, restated",
        content="Two deploys racing for the git ref lock make the pipeline fail",
    )

    related_ids = [r["id"] for r in ack.get("related", [])]
    assert rule["id"] in related_ids
    assert note["id"] in related_ids


def test_on_demand_notes_never_form_a_consolidation_cluster(repo):
    texts = [
        "We use JWT tokens for stateless authentication across all services",
        "We use JWT tokens for stateless authentication across every service",
        "We use JWT tokens for stateless authentication in all our services",
    ]
    for i, text in enumerate(texts):
        _backdate(_save(repo, f"Auth rule {i}", content=text)["id"], days=40)

    found = json.loads(find_consolidation_clusters(path=repo["path"], **_caller(repo)))

    assert found["clusters"] == []


def test_a_fresh_on_demand_note_does_not_flag_recent_activity(repo):
    texts = [
        "We use JWT tokens for stateless authentication across all services",
        "We use JWT tokens for stateless authentication across every service",
        "We use JWT tokens for stateless authentication in all our services",
    ]
    for i, text in enumerate(texts):
        ack = _save(repo, f"Auth note {i}", type="decision", content=text)
        _backdate(ack["id"], days=40)
    _save(
        repo,
        "Auth rule",
        content="We use JWT tokens for stateless authentication in all services",
    )

    clusters = repository.find_consolidation_clusters(repo["workspace"]["id"])

    assert len(clusters) == 1
    assert "recent_similar_activity" not in json.dumps(clusters, default=str)


def test_on_demand_is_readable_by_id(repo):
    rule = _save(repo, "Readable rule")

    row = json.loads(
        get_observation(path=repo["path"], observation_id=rule["id"], **_caller(repo))
    )

    assert row["title"] == "Readable rule"
    assert row["horizon"] == "on_demand"


@pytest.mark.parametrize("tool", [search, search_hybrid, search_similar])
def test_filtering_by_an_ordinary_type_does_not_unlock_on_demand(repo, tool):
    _save(repo, "Quokka shelved decision", type="decision", horizon="on_demand")
    _save(repo, "Quokka live decision", type="decision")

    rows = json.loads(
        tool(
            path=repo["path"],
            query="quokka decision",
            type="decision",
            **_caller(repo),
        )
    )

    assert _titles(rows) == ["Quokka live decision"]


def test_global_search_by_an_ordinary_type_does_not_unlock_on_demand(repo):
    marker = f"bandicoot{uuid.uuid4().hex}"
    _save(
        repo,
        "Shelved global decision",
        type="decision",
        horizon="on_demand",
        content=f"{marker} shelved",
    )
    _save(repo, "Live global decision", type="decision", content=f"{marker} live")

    rows = json.loads(search_global(repo["user_id"], marker, type="decision"))

    assert _titles(rows) == ["Live global decision"]


def test_listing_an_ordinary_type_reaches_on_demand_only_by_horizon(repo):
    _save(repo, "Shelved decision", type="decision", horizon="on_demand")
    _save(repo, "Live decision", type="decision")

    def _listed(**filters) -> list[str]:
        listing = json.loads(
            list_observations(path=repo["path"], **_caller(repo), **filters)
        )
        return _titles(listing["observations"])

    assert _listed(type="decision") == ["Live decision"]
    assert _listed(type="decision", horizon="on_demand") == ["Shelved decision"]
    assert _listed(horizon="on_demand") == ["Shelved decision"]
