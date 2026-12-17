"""The digest is shown to the USER at startup, so a leak here is the most
visible one there is: a sibling repo's todo list greeting you in a folder that
has nothing to do with it."""

import json
import uuid

import pytest

from memodi.database.connection import ensure_schema, get_connection
from memodi.tools.memory import digest_for_session_start, save
from memodi.tools.session import session_end, session_start

SUMMARY = """## Goal
Something in project A.

## Next Steps
- Finish the thing in A
"""


@pytest.fixture(autouse=True)
def setup_schema():
    ensure_schema()


def _close_session_with_summary(ws: dict, path: str, summary: str) -> None:
    common = dict(user_id=ws["user_id"], machine=ws["machine"])
    session_start(path=path, **common)
    session_end(path=path, summary=summary, **common)


def _digest(ws: dict, path: str) -> str:
    return json.loads(
        digest_for_session_start(
            path=path, user_id=ws["user_id"], machine=ws["machine"]
        )
    )["digest"]


def test_digest_does_not_show_a_sibling_projects_next_steps(registered_workspace):
    """The reported bug: opening an unrelated folder greeted the user with
    another project's pending list."""
    worked_in = f"{registered_workspace['root']}/test-proj-a-{uuid.uuid4()}"
    unrelated = f"{registered_workspace['root']}/test-proj-b-{uuid.uuid4()}"

    _close_session_with_summary(registered_workspace, worked_in, SUMMARY)

    assert "Finish the thing in A" not in _digest(registered_workspace, unrelated)


def test_digest_shows_its_own_projects_next_steps(registered_workspace):
    folder = f"{registered_workspace['root']}/test-proj-a-{uuid.uuid4()}"
    _close_session_with_summary(registered_workspace, folder, SUMMARY)

    assert "Finish the thing in A" in _digest(registered_workspace, folder)


def test_digest_in_a_child_inherits_the_root_containers_next_steps(
    registered_workspace,
):
    """Container-level work is the shared layer a child is entitled to — the
    same rule the observation read paths follow."""
    child = f"{registered_workspace['root']}/test-proj-a-{uuid.uuid4()}"
    root_summary = SUMMARY.replace(
        "Finish the thing in A", "Finish the container-wide thing"
    )
    _close_session_with_summary(
        registered_workspace, registered_workspace["root"], root_summary
    )

    assert "Finish the container-wide thing" in _digest(registered_workspace, child)


def test_digest_at_the_root_spans_every_project(registered_workspace):
    folder = f"{registered_workspace['root']}/test-proj-a-{uuid.uuid4()}"
    _close_session_with_summary(registered_workspace, folder, SUMMARY)

    assert "Finish the thing in A" in _digest(
        registered_workspace, registered_workspace["root"]
    )


def test_digest_is_empty_in_a_folder_with_no_project_and_no_container(
    registered_workspace,
):
    """The empty-scope trap: no project here and none at the root means
    NOTHING is in scope. The SQL predicate reads an empty id list as
    'no filter', so falling through would hand back the whole workspace —
    which is the leak, not the fix."""
    worked_in = f"{registered_workspace['root']}/test-proj-a-{uuid.uuid4()}"
    _close_session_with_summary(registered_workspace, worked_in, SUMMARY)

    fresh = f"{registered_workspace['root']}/never-opened-{uuid.uuid4()}"
    assert _digest(registered_workspace, fresh) == ""


def _save_todo(ws: dict, path: str, title: str) -> str:
    return json.loads(
        save(
            path=path,
            title=title,
            content=f"{title} body",
            type="decision",
            horizon="todo",
            user_id=ws["user_id"],
            machine=ws["machine"],
        )
    )["id"]


def _set_created_ago(obs_id: str, interval: str) -> None:
    conn = get_connection()
    if conn.info.transaction_status != 0:
        conn.rollback()
    conn.execute(
        f"UPDATE observations SET created_at = now() - interval '{interval}'"
        " WHERE id = %s",
        (obs_id,),
    )
    conn.commit()


def test_digest_shows_queued_duration_and_counter_without_child_name_in_child(
    registered_workspace,
):
    # Inside a child repo: header shows [5 of 6], lines carry XdYhZm / XhYm / Xm
    # queued durations, and the child project name is not repeated on each row.
    child_name = f"child-repo-{uuid.uuid4().hex[:8]}"
    child_path = f"{registered_workspace['root']}/{child_name}"
    ids = [_save_todo(registered_workspace, child_path, f"Task {i}") for i in range(6)]
    _set_created_ago(ids[5], "5 days 7 hours 59 minutes 15 seconds")
    _set_created_ago(ids[4], "7 hours 5 minutes 15 seconds")
    _set_created_ago(ids[3], "42 minutes 15 seconds")

    digest = _digest(registered_workspace, child_path)
    lines = digest.splitlines()

    assert "open todos [5 of 6]" in lines[0]
    task5 = next(line for line in lines if "Task 5" in line)
    task4 = next(line for line in lines if "Task 4" in line)
    task3 = next(line for line in lines if "Task 3" in line)
    assert f"[{ids[5][:4]}] (5d7h59m) Task 5" in task5
    assert f"[{ids[4][:4]}] (7h05m) Task 4" in task4
    assert f"[{ids[3][:4]}] (42m) Task 3" in task3
    assert child_name not in digest


def test_digest_at_workspace_root_shows_child_project_and_counter(
    registered_workspace,
):
    # At the workspace parent root: each todo line identifies its child project
    # alongside the queued duration, and the header shows [x of N].
    alpha = f"alpha-{uuid.uuid4().hex[:6]}"
    beta = f"beta-{uuid.uuid4().hex[:6]}"
    alpha_id = _save_todo(
        registered_workspace, f"{registered_workspace['root']}/{alpha}", "Alpha work"
    )
    beta_id = _save_todo(
        registered_workspace, f"{registered_workspace['root']}/{beta}", "Beta work"
    )
    _set_created_ago(alpha_id, "2 days 3 hours 4 minutes 15 seconds")
    _set_created_ago(beta_id, "15 minutes 15 seconds")

    digest = _digest(registered_workspace, registered_workspace["root"])
    lines = digest.splitlines()

    assert "open todos [2 of 2]" in lines[0]
    alpha_line = next(line for line in lines if "Alpha work" in line)
    beta_line = next(line for line in lines if "Beta work" in line)
    assert f"[{alpha_id[:4]}] ({alpha} · 2d3h04m) Alpha work" in alpha_line
    assert f"[{beta_id[:4]}] ({beta} · 15m) Beta work" in beta_line
