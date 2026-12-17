"""Contract and hook tests for the Antigravity (agy) plugin and installers."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin" / "antigravity"
MANIFEST = PLUGIN / "plugin.json"
HOOKS_JSON = PLUGIN / "hooks.json"
RULES_FILE = PLUGIN / "rules" / "AGENTS.md"
SKILLS_DIR = PLUGIN / "skills"
SESSION_START_HOOK = PLUGIN / "scripts" / "session-start.sh"
SESSION_DIGEST_HOOK = PLUGIN / "scripts" / "session-digest.sh"
PRINT_DIGEST_SCRIPT = PLUGIN / "scripts" / "print-digest.sh"
PROMPT_SEARCH_HOOK = PLUGIN / "scripts" / "prompt-search.sh"
LOGIN_SCRIPT = SKILLS_DIR / "memodi-login" / "scripts" / "login.sh"
INSTALLER = ROOT / "install-agy.sh"
UNINSTALLER = ROOT / "uninstall-agy.sh"

_PROHIBITION_MARKERS = ("do not", "never", "not call", "no llames")
_EXPECTED_SKILLS = (
    "memodi-start",
    "memodi-end",
    "memodi-forget",
    "memodi-login",
    "memodi-logout",
)


def _lines_instructing(text: str, what: str) -> list[str]:
    return [
        line
        for line in text.splitlines()
        if what in line
        and not any(marker in line.lower() for marker in _PROHIBITION_MARKERS)
    ]


class _MockMemodiServer:
    """Minimal HTTP server recording hook calls and serving canned replies."""

    def __init__(self, responses: dict[str, tuple[int, Any]] | None = None) -> None:
        self.responses = responses or {}
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.requests.append({"method": "GET", "path": self.path})
                status, body = outer.responses.get(self.path, (406, ""))
                raw = body if isinstance(body, bytes) else str(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
                try:
                    parsed = json.loads(raw_body)
                except Exception:
                    parsed = raw_body
                outer.requests.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": parsed,
                    }
                )
                status, body = outer.responses.get(self.path, (200, {}))
                payload = (
                    body.encode()
                    if isinstance(body, str)
                    else json.dumps(body).encode()
                )
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args: object) -> None:
                pass

        self._server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _MockMemodiServer:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_antigravity_manifest_is_valid_and_has_no_secrets() -> None:
    raw = MANIFEST.read_text()
    manifest = json.loads(raw)

    assert manifest["name"] == "memodi"
    assert manifest["displayName"] == "Memodi"
    assert manifest["version"]
    assert "mmd_" not in raw


def test_antigravity_hooks_json_uses_native_schema_and_executable_scripts() -> None:
    hooks = json.loads(HOOKS_JSON.read_text())
    memodi_hooks = hooks["memodi"]

    assert len(memodi_hooks["SessionStart"]) == 2
    assert len(memodi_hooks["PreInvocation"]) == 1

    for event_name in ("SessionStart", "PreInvocation"):
        for handler in memodi_hooks[event_name]:
            assert handler["type"] == "command"
            cmd = handler["command"]
            assert cmd.startswith("./scripts/")
            script_path = PLUGIN / cmd.removeprefix("./")
            assert script_path.is_file()
            assert os.access(script_path, os.X_OK)


def test_antigravity_rules_respects_size_cap_and_hook_contract() -> None:
    raw = RULES_FILE.read_bytes()
    text = raw.decode("utf-8")

    # Antigravity truncates rule files above 24,000 bytes.
    assert len(raw) < 24_000
    assert _lines_instructing(text, "memodi_session_start") == []
    assert "memodi_context" in text
    assert "memodi_list_todos" in text
    assert "memodi_resolve_todo" in text
    assert "memodi_session_end" in text
    assert "not_started" in text
    assert "/memodi-start" in text


def test_antigravity_skills_have_valid_frontmatter_and_no_session_start() -> None:
    for skill_name in _EXPECTED_SKILLS:
        skill_file = SKILLS_DIR / skill_name / "SKILL.md"
        assert skill_file.is_file(), f"Missing {skill_file}"
        text = skill_file.read_text()
        assert f"name: {skill_name}" in text
        assert "disable-model-invocation: true" in text
        assert _lines_instructing(text, "memodi_session_start") == []


def test_session_start_hook_emits_protojson_and_opens_session(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "repo"
    workspace.mkdir()

    with _MockMemodiServer() as server:
        result = subprocess.run(
            ["sh", str(SESSION_START_HOOK)],
            input=json.dumps(
                {
                    "conversationId": "conv-123",
                    "workspacePaths": [str(workspace)],
                    "hookEventName": "SessionStart",
                }
            ),
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "MEMODI_URL": server.url,
                "MEMODI_API_KEY": "mmd_test_key_1234567890",
                "MEMODI_MACHINE": "test-host",
            },
            check=False,
        )

        assert result.returncode == 0, result.stderr
        output = json.loads(result.stdout)
        steps = output["injectSteps"]
        assert len(steps) == 1
        msg = steps[0]["systemMessage"]["systemMessage"]
        assert str(workspace) in msg
        assert 'client_session_id: "conv-123"' in msg
        assert "/memodi-start" in msg

        posts = [r for r in server.requests if r["path"] == "/hooks/session-start"]
        assert len(posts) == 1
        assert posts[0]["body"] == {
            "path": str(workspace),
            "client_session_id": "conv-123",
        }
        assert not any(r["path"] == "/mcp" for r in server.requests)


def test_session_start_hook_warns_when_unauthenticated(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "MEMODI_API_KEY"}
    result = subprocess.run(
        ["sh", str(SESSION_START_HOOK)],
        input=json.dumps({"cwd": str(tmp_path), "conversationId": "conv-1"}),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    msg = output["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "/memodi-login" in msg


def test_session_digest_hook_emits_user_markdown_only(tmp_path: Path) -> None:
    with _MockMemodiServer(
        {"/hooks/digest": (200, {"digest": "Open todos:\n- [abcd] Ship agy plugin"})}
    ) as server:
        result = subprocess.run(
            ["sh", str(SESSION_DIGEST_HOOK)],
            input=json.dumps({"cwd": str(tmp_path)}),
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "MEMODI_URL": server.url,
                "MEMODI_API_KEY": "mmd_test_key_1234567890",
                "MEMODI_MACHINE": "test-host",
            },
            check=False,
        )

        assert result.returncode == 0, result.stderr
        output = json.loads(result.stdout)
        step = output["injectSteps"][0]["systemMessage"]
        assert step["systemMessage"] == ""
        assert "Ship agy plugin" in step["metadata"]["user_markdown"]


def test_prompt_search_hook_gates_on_invocation_zero_and_injects_matches(
    tmp_path: Path,
) -> None:
    rows = [
        {
            "id": "obs-1",
            "type": "decision",
            "title": "Use Streamable HTTP for MCP",
            "topic_key": "architecture/mcp",
            "project": "memodi",
        }
    ]
    with _MockMemodiServer({"/hooks/prompt-search": (200, rows)}) as server:
        env = {
            **os.environ,
            "MEMODI_URL": server.url,
            "MEMODI_API_KEY": "mmd_test_key_1234567890",
            "MEMODI_MACHINE": "test-host",
        }

        # invocationNum != 0 must short-circuit with {} and zero HTTP calls
        skipped = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 1,
                    "lastUserInput": "how does mcp work?",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert skipped.returncode == 0
        assert json.loads(skipped.stdout) == {}
        assert server.requests == []

        # invocationNum == 0 queries /hooks/prompt-search and injects pointers
        matched = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 0,
                    "lastUserInput": "how does mcp work?",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )
        assert matched.returncode == 0, matched.stderr
        output = json.loads(matched.stdout)
        msg = output["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "Use Streamable HTTP for MCP" in msg
        assert "architecture/mcp" in msg
        assert not any(r["path"] == "/mcp" for r in server.requests)


def test_prompt_search_hook_dedupes_seen_observations_within_conversation(
    tmp_path: Path,
) -> None:
    # Full-session dedupe: once an observation id is injected in a conversation,
    # subsequent turns with the same conversationId skip it and inject only new ids.
    obs_1 = {
        "id": "obs-1",
        "type": "decision",
        "title": "First note",
        "topic_key": "arch/one",
        "project": "memodi",
    }
    obs_2 = {
        "id": "obs-2",
        "type": "discovery",
        "title": "Second note",
        "project": "memodi",
    }
    obs_3 = {
        "id": "obs-3",
        "type": "bugfix",
        "title": "Third note",
        "project": "memodi",
    }

    env = {
        **os.environ,
        "TMPDIR": str(tmp_path),
        "MEMODI_API_KEY": "mmd_test_key_1234567890",
        "MEMODI_MACHINE": "test-host",
    }

    with _MockMemodiServer({"/hooks/prompt-search": (200, [obs_1, obs_2])}) as server:
        turn1 = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 0,
                    "conversationId": "conv-dedupe-1",
                    "lastUserInput": "first turn",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env={**env, "MEMODI_URL": server.url},
            check=False,
        )
        assert turn1.returncode == 0
        msg1 = json.loads(turn1.stdout)["injectSteps"][0]["systemMessage"][
            "systemMessage"
        ]
        assert "First note" in msg1
        assert "Second note" in msg1

        # Repeating the same rows in the same conversation injects nothing.
        turn2 = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 0,
                    "conversationId": "conv-dedupe-1",
                    "lastUserInput": "second turn",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env={**env, "MEMODI_URL": server.url},
            check=False,
        )
        assert turn2.returncode == 0
        assert json.loads(turn2.stdout) == {}

        # A different conversation still receives obs_1 and obs_2.
        other_conv = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 0,
                    "conversationId": "conv-dedupe-2",
                    "lastUserInput": "fresh session",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env={**env, "MEMODI_URL": server.url},
            check=False,
        )
        assert other_conv.returncode == 0
        other_msg = json.loads(other_conv.stdout)["injectSteps"][0]["systemMessage"][
            "systemMessage"
        ]
        assert "First note" in other_msg

    # When a later turn returns one seen row and one new row, only the new row prints.
    with _MockMemodiServer({"/hooks/prompt-search": (200, [obs_1, obs_3])}) as server:
        turn3 = subprocess.run(
            ["sh", str(PROMPT_SEARCH_HOOK)],
            input=json.dumps(
                {
                    "invocationNum": 0,
                    "conversationId": "conv-dedupe-1",
                    "lastUserInput": "third turn",
                    "cwd": str(tmp_path),
                }
            ),
            text=True,
            capture_output=True,
            env={**env, "MEMODI_URL": server.url},
            check=False,
        )
        assert turn3.returncode == 0
        msg3 = json.loads(turn3.stdout)["injectSteps"][0]["systemMessage"][
            "systemMessage"
        ]
        assert "First note" not in msg3
        assert "Third note" in msg3


def test_print_digest_script_prints_plain_text_and_is_silent_on_empty(
    tmp_path: Path,
) -> None:
    assert os.access(PRINT_DIGEST_SCRIPT, os.X_OK)

    with _MockMemodiServer(
        {"/hooks/digest": (200, {"digest": "memodi — open todos\n  1. [abcd] Task"})}
    ) as server:
        result = subprocess.run(
            ["sh", str(PRINT_DIGEST_SCRIPT), str(tmp_path)],
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "MEMODI_URL": server.url,
                "MEMODI_API_KEY": "mmd_test_key_1234567890",
                "MEMODI_MACHINE": "test-host",
            },
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert "1. [abcd] Task" in result.stdout
        assert result.stdout.endswith("\n\n")

    with _MockMemodiServer({"/hooks/digest": (200, {"digest": ""})}) as server:
        empty = subprocess.run(
            ["sh", str(PRINT_DIGEST_SCRIPT), str(tmp_path)],
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "MEMODI_URL": server.url,
                "MEMODI_API_KEY": "mmd_test_key_1234567890",
                "MEMODI_MACHINE": "test-host",
            },
            check=False,
        )
        assert empty.returncode == 0
        assert empty.stdout == ""


def test_agy_scripts_have_valid_shell_syntax() -> None:
    for script in (
        INSTALLER,
        UNINSTALLER,
        SESSION_START_HOOK,
        SESSION_DIGEST_HOOK,
        PRINT_DIGEST_SCRIPT,
        PROMPT_SEARCH_HOOK,
        LOGIN_SCRIPT,
    ):
        result = subprocess.run(
            ["sh", "-n", str(script)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"{script}: {result.stderr}"


def test_agy_installer_and_uninstaller_configure_and_clean_up_without_leaking_key(
    tmp_path: Path,
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    command_log = tmp_path / "agy.log"
    home = tmp_path / "home"
    home.mkdir()

    # Fake agy CLI that writes mcp_config.json on `mcp add` and logs calls
    agy = fake_bin / "agy"
    agy.write_text(
        """#!/bin/sh
printf "%s\\n" "$*" >> "$AGY_LOG"
if [ "$1" = "mcp" ] && [ "$2" = "add" ]; then
  mkdir -p "$HOME/.gemini/config"
  cat > "$HOME/.gemini/config/mcp_config.json" <<'JSON'
{
  "mcpServers": {
    "memodi": {
      "serverUrl": "https://memodi.valdoh.com/mcp",
      "headers": {
        "X-Memodi-Api-Key": "placeholder",
        "X-Memodi-Machine": "test-machine"
      }
    }
  }
}
JSON
fi
"""
    )
    agy.chmod(0o755)

    curl = fake_bin / "curl"
    curl.write_text('#!/bin/sh\nprintf "200"\n')
    curl.chmod(0o755)

    api_key = "mmd_test_key_that_must_stay_private"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}:{os.environ['PATH']}",
        "HOME": str(home),
        "SHELL": "/bin/zsh",
        "AGY_LOG": str(command_log),
        "MEMODI_API_KEY": api_key,
        "MEMODI_MACHINE": "test-machine",
    }

    install_res = subprocess.run(
        ["sh", str(INSTALLER)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert install_res.returncode == 0, install_res.stderr
    assert api_key not in install_res.stdout
    assert api_key not in install_res.stderr

    # Verify eager core tools were added to mcp_config.json
    mcp_cfg = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text())
    tools = mcp_cfg["mcpServers"]["memodi"]["tools"]
    for core_tool in (
        "memodi_save",
        "memodi_search_hybrid",
        "memodi_context",
        "memodi_workspace_start",
        "memodi_ping",
        "memodi_relate",
        "memodi_list_todos",
        "memodi_resolve_todo",
    ):
        assert tools[core_tool]["eager"] is True

    # Verify permission was added
    settings_path = home / ".gemini" / "antigravity-cli" / "settings.json"
    settings = json.loads(settings_path.read_text())
    assert "mcp(memodi/*)" in settings["permissions"]["allow"]

    # Verify shell rc persisted env vars and startup digest wrapper
    shell_rc = (home / ".zshrc").read_text()
    assert f'export MEMODI_API_KEY="{api_key}"' in shell_rc
    assert 'export MEMODI_MACHINE="test-machine"' in shell_rc
    assert "# >>> memodi agy digest >>>" in shell_rc
    assert "print-digest.sh" in shell_rc

    # Verify uninstaller removes permission, MCP server, plugin, and wrapper
    uninstall_res = subprocess.run(
        ["sh", str(UNINSTALLER)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert uninstall_res.returncode == 0, uninstall_res.stderr
    settings_after = json.loads(settings_path.read_text())
    assert "mcp(memodi/*)" not in settings_after["permissions"]["allow"]
    shell_rc_after = (home / ".zshrc").read_text()
    assert "# >>> memodi agy digest >>>" not in shell_rc_after
    assert f'export MEMODI_API_KEY="{api_key}"' in shell_rc_after
    logged = command_log.read_text().splitlines()
    assert "mcp remove memodi" in logged
    assert "plugin uninstall memodi" in logged
