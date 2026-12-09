"""Tests for Streamable HTTP SSE header flushing and summary section parsing."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request

import uvicorn

from memodi.server import _MemodiFastMCP
from memodi.tools.memory import _summary_sections


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_test_mcp_server():
    app_mcp = _MemodiFastMCP("test-memodi")

    @app_mcp.tool()
    def ping() -> str:
        return "pong"

    port = _free_port()
    asgi = app_mcp.streamable_http_app()
    config = uvicorn.Config(asgi, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if server.started:
            break
        time.sleep(0.02)
    assert server.started, "Test uvicorn server failed to start"
    return app_mcp, server, thread, f"http://127.0.0.1:{port}/mcp"


def _stop_test_mcp_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=5.0)


def test_get_mcp_sse_flushes_initial_comment_immediately_and_sets_no_buffering() -> (
    None
):
    """GET /mcp must emit an initial SSE comment immediately so reverse proxies
    (Cloudflare Tunnel) flush HTTP 200 headers in milliseconds instead of
    buffering until sse_starlette's 15s keep-alive ping."""
    _, server, thread, url = _start_test_mcp_server()
    try:
        init_req = urllib.request.Request(
            url,
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1.0"},
                    },
                }
            ).encode(),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            method="POST",
        )
        with urllib.request.urlopen(init_req, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("x-accel-buffering") == "no"
            sid = resp.headers.get("mcp-session-id")
            assert sid
            post_body = resp.read().decode("utf-8")
            assert post_body.startswith("event: message")

        t0 = time.monotonic()
        sse_req = urllib.request.Request(
            url,
            headers={
                "Accept": "text/event-stream",
                "Mcp-Session-Id": sid,
            },
            method="GET",
        )
        with urllib.request.urlopen(sse_req, timeout=2) as sse_resp:
            assert sse_resp.status == 200
            assert sse_resp.headers.get("content-type", "").startswith(
                "text/event-stream"
            )
            assert sse_resp.headers.get("x-accel-buffering") == "no"
            first_line = sse_resp.readline()
            blank_line = sse_resp.readline()
            elapsed = time.monotonic() - t0
            assert first_line == b": connected\n"
            assert blank_line == b"\n"
            assert elapsed < 1.0, f"SSE first byte took too long: {elapsed:.2f}s"
    finally:
        _stop_test_mcp_server(server, thread)


def test_get_mcp_without_sse_accept_returns_406_without_leaking_session() -> None:
    app_mcp, server, thread, url = _start_test_mcp_server()
    try:
        probe_req = urllib.request.Request(
            url,
            headers={"Accept": "*/*"},
            method="GET",
        )
        try:
            urllib.request.urlopen(probe_req, timeout=5)
            raise AssertionError("Expected HTTP 406")
        except urllib.error.HTTPError as err:
            assert err.code == 406
            payload = json.loads(err.read().decode("utf-8"))
            assert payload["error"]["code"] == -32000
            assert "text/event-stream" in payload["error"]["message"]

        assert app_mcp._session_manager is not None
        assert app_mcp._session_manager._server_instances == {}
    finally:
        _stop_test_mcp_server(server, thread)


def test_summary_sections_parses_plain_and_bold_headings_without_leaking_gotchas() -> (
    None
):
    summary = (
        "Goal: ship TalkBuddy MVP to production.\n\n"
        "Accomplished:\n"
        "- PR #1 merged.\n\n"
        "Next steps:\n"
        "1. Deepgram Aura-2 TTS for a natural voice.\n"
        "2. Access token field in Settings.\n"
        "3. User accounts/login + per-user quotas.\n"
        "Gotchas: wireless adb drops on screen lock.\n"
    )
    sections = _summary_sections(summary)
    assert sections["goal"] == ["ship TalkBuddy MVP to production."]
    assert sections["next steps"] == [
        "Deepgram Aura-2 TTS for a natural voice.",
        "Access token field in Settings.",
        "User accounts/login + per-user quotas.",
    ]
    assert sections["gotchas"] == ["wireless adb drops on screen lock."]


def test_summary_sections_keeps_markdown_headings_and_colon_bullets() -> None:
    summary = (
        "## Goal\nShip v0.37.0.\n\n"
        "## Next Steps\n"
        "- Pre-existing: ruff format flags repository.py.\n"
        "- Still open from before: todo 79ab.\n"
        "**Relevant Files:**\n"
        "- src/memodi/server.py\n"
    )
    sections = _summary_sections(summary)
    assert sections["next steps"] == [
        "Pre-existing: ruff format flags repository.py.",
        "Still open from before: todo 79ab.",
    ]
    assert sections["relevant files"] == ["src/memodi/server.py"]


def test_summary_sections_parses_inline_next_steps() -> None:
    sections = _summary_sections("**Next Steps:** Ship the patch and restart systemd.")
    assert sections["next steps"] == ["Ship the patch and restart systemd."]
