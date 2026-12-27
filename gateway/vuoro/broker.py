"""One systemd socket request. Only this root-owned component can use Docker."""

import json
import os
import pwd
import re
import socket
import struct
import subprocess
import sys
from pathlib import Path

WORKSPACE = "/home/node/.openclaw/workspace"
SCRIPT = Path(__file__).with_name("workspace.cjs").read_text()
READ = ["node", "-e", Path(__file__).with_name("readiness.cjs").read_text()]
PACK_LIMIT = 64 * 1024 * 1024


def execute(args, data=b""):
    result = subprocess.run(
        args,
        input=data,
        capture_output=True,
        check=True,
        timeout=120 if data else 75,
        env=os.environ.copy(),
    )
    if args == ["node", "openclaw.mjs", "--version"]:
        version = re.fullmatch(
            rb"(?:OpenClaw )?([0-9]+\.[0-9]+\.[0-9]+(?:-[\w.-]+)?)(?: \([\w.-]+\))?",
            result.stdout.strip(),
        )
        return version[1].decode() if version else None
    return json.loads(result.stdout)


def handle(stream):
    line = stream.readline(1025)
    if len(line) > 1024 or not line.endswith(b"\n"):
        return None
    request = json.loads(line)
    if (
        not isinstance(request, list)
        or not request
        or not all(isinstance(v, str) for v in request)
    ):
        return None
    if len(request) == 1:
        if stream.read(1):
            return None
        if request[0] in ("health", "agents", "codex", "claude"):
            return execute(READ + request)
        if request == ["version"]:
            return execute(["node", "openclaw.mjs", "--version"])
        if request == ["workspace"]:
            return execute(["node", "-e", SCRIPT, WORKSPACE])
        return None
    if len(request) != 4 or request[0] not in ("connect", "refresh"):
        return None
    _, slug, tip, branch = request
    match = re.fullmatch(r"([a-z0-9][a-z0-9-]{0,38})/([a-z0-9._-]{1,100})", slug)
    if (
        not match
        or match[1].endswith("-")
        or "--" in match[1]
        or match[2] in (".", "..")
        or not re.fullmatch(r"[a-f0-9]{40}", tip)
        or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", branch)
    ):
        return None
    pack = stream.read(PACK_LIMIT + 1)
    if not pack.startswith(b"PACK") or len(pack) > PACK_LIMIT:
        return None
    # Re-check the active target at the privilege boundary after the download.
    agents = execute(READ + ["agents"])
    if not isinstance(agents, list) or not all(
        isinstance(a, dict) and type(a.get("isDefault")) is bool for a in agents
    ):
        return None
    if [a.get("workspace") for a in agents if a["isDefault"]] != [WORKSPACE]:
        return None
    return execute(
        ["node", "-e", SCRIPT, WORKSPACE, slug, tip, branch, request[0]], pack
    )


