#!/usr/bin/env python3
"""Claude Code SessionStart hook: load the personal-kg profile into the new session.

Calls the server's get_profile tool over MCP streamable HTTP and prints it as
additionalContext, so most questions about the user need no tool call at all.

- Connection: KG_PROFILE_URL / KG_PROFILE_TOKEN, or else the user-scope
  `personal-kg` entry in ~/.claude.json (the same URL and token Claude Code uses).
  The token is never printed or logged.
- If the server is unreachable, the last profile fetched (at most CACHE_MAX_AGE
  old) is used instead; with no cache, the hook prints nothing and the session
  starts normally.
- Standard library only, so it runs with any python3: `python3 -I kg-profile-hook.py`.

Register in ~/.claude/settings.json:
  "SessionStart": [{"matcher": "startup|clear|compact",
                    "hooks": [{"type": "command", "timeout": 10,
                               "command": "python3 -I /path/to/kg-profile-hook.py"}]}]
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
CACHE = HOME / ".claude" / "kg-profile-cache.md"
LOG = HOME / ".claude" / "kg-profile.log"
CACHE_MAX_AGE = 3 * 24 * 3600
TIMEOUT_SECONDS = 5
SERVER_NAME = "personal-kg"
TOOL = os.environ.get("KG_PROFILE_TOOL", "get_profile")  # override only for testing


def log(message: str) -> None:
    try:
        with LOG.open("a") as f:
            f.write(f"{time.strftime('%F %T')} {message}\n")
    except OSError:
        pass


def connection() -> tuple[str, str]:
    url = os.environ.get("KG_PROFILE_URL")
    token = os.environ.get("KG_PROFILE_TOKEN")
    if url and token:
        return url, f"Bearer {token}"
    config = json.loads((HOME / ".claude.json").read_text())
    server = config["mcpServers"][SERVER_NAME]
    return server["url"], server["headers"]["Authorization"]


def call_tool(url: str, authorization: str) -> str:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": TOOL, "arguments": {}}}
    ).encode()
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": authorization,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        raw = response.read().decode()
        streamed = "text/event-stream" in response.headers.get("Content-Type", "")

    # The server is stateless, so it may answer as one JSON body or as SSE events.
    messages = (
        [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:")]
        if streamed
        else [json.loads(raw)]
    )
    for message in messages:
        if message.get("id") != 1:
            continue
        if "error" in message:
            raise RuntimeError(f"MCP error: {message['error'].get('message')}")
        result = message["result"]
        text = "\n".join(c["text"] for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise RuntimeError(f"tool error: {text[:200]}")
        return text
    raise RuntimeError("no response to the tool call")


def main() -> None:
    if os.environ.get("KG_SYNC_RUNNING"):  # the SessionEnd kg-sync headless run
        return
    try:
        json.load(sys.stdin)  # hook input; read so the pipe closes cleanly
    except ValueError:
        pass

    try:
        profile = call_tool(*connection())
        CACHE.write_text(profile)
        CACHE.chmod(0o600)
        note = ""
    except Exception as exc:  # any failure: fall back, never block the session
        log(f"fetch failed: {type(exc).__name__}: {str(exc)[:200]}")
        try:
            age = time.time() - CACHE.stat().st_mtime
        except OSError:
            return
        if age > CACHE_MAX_AGE:
            return
        profile = CACHE.read_text()
        note = f"\n\n_(personal-kg was unreachable; cached copy from {int(age // 3600)}h ago)_"

    context = (
        "Below is a digest of the user from their personal knowledge graph (personal-kg MCP). "
        "Use it as background. For details, history, or anything not shown, call "
        "personal-kg search / get_context rather than guessing.\n\n" + profile + note
    )
    json.dump(
        {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}},
        sys.stdout,
        ensure_ascii=False,
    )


if __name__ == "__main__":
    main()
