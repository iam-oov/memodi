import json
import threading
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from memodi.config import settings
from memodi.database import repository
from memodi.database.connection import ensure_schema, get_connection
from memodi.tools.memory import (
    delete,
    get_observation,
    list_observations,
    save,
    update_metadata,
)
from tests.test_tools_memory import _cleanup_workspace, _extra_workspace


@pytest.fixture(autouse=True)
def _schema():
    ensure_schema()


@pytest.fixture
def repo(registered_workspace):
    name = f"test-metadata-{uuid.uuid4()}"
    return {
        **registered_workspace,
        "name": name,
        "path": f"{registered_workspace['root']}/{name}",
    }


def _caller(ws: dict) -> dict:
    return {"user_id": ws["user_id"], "machine": ws["machine"]}


def _save(ws: dict, title: str, type: str = "rule", **extra) -> dict:
    return json.loads(
        save(
            path=ws["path"],
            title=title,
            content=f"{title} about the bilby ledger {uuid.uuid4()}",
            type=type,
            **_caller(ws),
            **extra,
        )
    )


def _update(ws: dict, observation_id: str, **changes) -> dict:
    return json.loads(
        update_metadata(
            path=ws["path"], observation_id=observation_id, **_caller(ws), **changes
        )
    )


def _read(ws: dict, observation_id: str) -> dict:
    return json.loads(
        get_observation(path=ws["path"], observation_id=observation_id, **_caller(ws))
    )


def _age(observation_id: str, days: int) -> None:
    conn = get_connection()
    if conn.info.transaction_status != 0:
        conn.rollback()
    conn.execute(
        "UPDATE observations SET updated_at = now() - make_interval(days => %s)"
        " WHERE id = %s",
        (days, observation_id),
    )
    conn.commit()


def test_set_writes_keys_and_keeps_the_others(repo):
    obs = _save(repo, "Rule", metadata={"status": "proposed", "owner": "ana"})

    ack = _update(repo, obs["id"], set={"status": "active", "confirmed_by": "ana"})

    assert ack["updated"] is True
    assert ack["metadata"] == {
        "status": "active",
        "owner": "ana",
        "confirmed_by": "ana",
    }


def test_set_replaces_a_nested_value_as_a_whole(repo):
    obs = _save(repo, "Rule", metadata={"source": {"mr": 1, "author": "ana"}})

    ack = _update(repo, obs["id"], set={"source": {"mr": 2}})

    assert ack["metadata"]["source"] == {"mr": 2}


def test_unset_removes_keys_and_ignores_missing_ones(repo):
    obs = _save(repo, "Rule", metadata={"status": "active", "note": "temp"})

    ack = _update(repo, obs["id"], unset=["note", "never_stored"])

    assert ack["metadata"] == {"status": "active"}


def test_increment_starts_a_missing_counter_at_zero(repo):
    obs = _save(repo, "Rule")

    first = _update(repo, obs["id"], increment={"applied": 1})
    second = _update(repo, obs["id"], increment={"applied": 2, "dismissed": 1})

    assert first["metadata"] == {"applied": 1}
    assert second["metadata"] == {"applied": 3, "dismissed": 1}


def test_a_negative_increment_subtracts(repo):
    obs = _save(repo, "Rule", metadata={"applied": 5})

    assert _update(repo, obs["id"], increment={"applied": -2})["metadata"] == {
        "applied": 3
    }


def test_set_unset_and_increment_apply_together(repo):
    obs = _save(repo, "Rule", metadata={"status": "proposed", "draft": True})

    ack = _update(
        repo,
        obs["id"],
        set={"status": "active"},
        unset=["draft"],
        increment={"applied": 1},
    )

    assert ack["metadata"] == {"status": "active", "applied": 1}


def test_title_content_and_revision_are_untouched(repo):
    obs = _save(repo, "Stable rule")
    before = _read(repo, obs["id"])

    _update(repo, obs["id"], set={"status": "active"})

    after = _read(repo, obs["id"])
    assert after["title"] == before["title"]
    assert after["content"] == before["content"]
    assert after["revision_count"] == before["revision_count"]


def test_affects_survives_and_cannot_be_changed_here(repo):
    obs = _save(repo, "Shared rule", affects=["other-repo"])

    refused = _update(repo, obs["id"], set={"affects": []})
    allowed = _update(repo, obs["id"], set={"status": "active"})

    assert refused["type"] == "validation"
    assert allowed["metadata"] == {"affects": ["other-repo"], "status": "active"}


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"set": {}, "unset": [], "increment": {}},
        {"set": {"status": "a"}, "unset": ["status"]},
        {"set": {"applied": 1}, "increment": {"applied": 1}},
        {"increment": {"applied": 0}},
        {"increment": {"applied": 1.5}},
        {"increment": {"applied": True}},
        {"increment": {"applied": "1"}},
        {"set": {"": "blank key"}},
        {"set": {"k" * 65: "long key"}},
        {"unset": ["affects"]},
        {"increment": {"affects": 1}},
        {"set": {"blob": "x" * (16 * 1024)}},
        {"set": {f"key_{i}": i for i in range(21)}},
    ],
)
def test_invalid_changes_are_rejected_and_nothing_is_written(repo, changes):
    obs = _save(repo, "Rule", metadata={"status": "proposed"})

    ack = _update(repo, obs["id"], **changes)

    assert ack["type"] == "validation"
    assert _read(repo, obs["id"])["metadata"] == {"status": "proposed"}


def test_incrementing_a_non_number_refuses_the_whole_call(repo):
    obs = _save(repo, "Rule", metadata={"applied": "many", "status": "proposed"})

    ack = _update(repo, obs["id"], set={"status": "active"}, increment={"applied": 1})

    assert ack["updated"] is False
    assert "applied" in ack["error"]
    assert _read(repo, obs["id"])["metadata"] == {
        "applied": "many",
        "status": "proposed",
    }


def test_invalid_and_unknown_ids_are_refused(repo):
    malformed = _update(repo, "not-an-id", set={"status": "active"})
    unknown = _update(repo, str(uuid.uuid4()), set={"status": "active"})

    assert malformed["type"] == "validation"
    assert unknown["updated"] is False
    assert "not found" in unknown["error"]


def test_a_deleted_observation_cannot_be_updated(repo):
    obs = _save(repo, "Doomed rule")
    delete(path=repo["path"], observation_id=obs["id"], **_caller(repo))

    ack = _update(repo, obs["id"], set={"status": "active"})

    assert ack["updated"] is False
    assert "not found" in ack["error"]


def test_a_superseded_observation_points_at_its_replacement(repo):
    old = _save(repo, "Old rule")
    new = _save(repo, "New rule", supersedes=old["id"])

    ack = _update(repo, old["id"], set={"status": "active"})

    assert ack["updated"] is False
    assert new["id"] in ack["error"]


def test_another_workspace_cannot_be_reached(repo):
    other = _extra_workspace(repo["user_id"])
    try:
        foreign = json.loads(
            save(
                path=f"{other['root']}/elsewhere",
                title="Foreign rule",
                content="Lives in another workspace",
                type="rule",
                **_caller(other),
            )
        )

        ack = _update(repo, foreign["id"], set={"status": "active"})

        assert ack["updated"] is False
        assert "not found" in ack["error"]
    finally:
        _cleanup_workspace(other["workspace"])


def test_set_bumps_updated_at_but_a_bare_increment_does_not(repo):
    obs = _save(repo, "Rule")
    _age(obs["id"], days=30)
    aged = _read(repo, obs["id"])["updated_at"]

    counted = _update(repo, obs["id"], increment={"applied": 1})
    transitioned = _update(repo, obs["id"], set={"status": "active"})

    assert counted["updated_at"] == aged
    assert transitioned["updated_at"] > aged


def test_status_lifecycle_survives_a_content_upsert(repo):
    key = "review/raw-sql-in-migrations"
    rule = _save(repo, "Raw SQL is fine in migrations", topic_key=key)
    _update(repo, rule["id"], set={"status": "proposed"})

    def _active() -> list[str]:
        listing = json.loads(
            list_observations(
                path=repo["path"],
                type="rule",
                metadata={"status": "active"},
                **_caller(repo),
            )
        )
        return [row["id"] for row in listing["observations"]]

    assert _active() == []

    _update(repo, rule["id"], set={"status": "active", "confirmed_by": "ana"})
    _update(repo, rule["id"], increment={"applied": 1})
    _save(repo, "Raw SQL is fine in migrations, reworded", topic_key=key)

    assert _active() == [rule["id"]]
    assert _read(repo, rule["id"])["metadata"] == {
        "status": "active",
        "confirmed_by": "ana",
        "applied": 1,
    }


def test_concurrent_increments_never_lose_an_update(repo, monkeypatch):
    obs = _save(repo, "Busy rule")
    workspace_id = repo["workspace"]["id"]
    workers, rounds = 4, 25
    local = threading.local()
    opened: list[psycopg.Connection] = []
    failures: list[Exception] = []

    def _own_connection() -> psycopg.Connection:
        if not hasattr(local, "conn"):
            local.conn = psycopg.connect(settings.db_url, row_factory=dict_row)
            opened.append(local.conn)
        return local.conn

    def _hammer() -> None:
        try:
            for _ in range(rounds):
                repository.update_observation_metadata(
                    obs["id"], workspace_id, {}, [], {"applied": 1}
                )
        except Exception as error:
            failures.append(error)

    monkeypatch.setattr(repository, "get_connection", _own_connection)
    threads = [threading.Thread(target=_hammer) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    monkeypatch.undo()
    for conn in opened:
        conn.close()

    assert failures == []
    assert len(opened) == workers
    assert _read(repo, obs["id"])["metadata"] == {"applied": workers * rounds}
