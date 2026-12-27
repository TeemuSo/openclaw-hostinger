"""Strict boundary around the VPS GitHub CLI and fixed-action local broker."""

import json
import os
import re
import socket
import subprocess
import tempfile

from github_device import AuthError, device, environment

WORKSPACE = "/home/node/.openclaw/workspace"

REPO = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})"
)


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def probe(args, data=b""):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(150 if data else 80)
            conn.connect("/broker/operations.sock")
            conn.sendall(json.dumps(args).encode() + b"\n")
            if data:
                conn.sendall(data)
            conn.shutdown(socket.SHUT_WR)
            with conn.makefile("rb") as stream:
                return json.loads(stream.readline(1024 * 1024))
    except (OSError, ValueError):
        return None


def github_available():
    try:
        return device.login()
    except AuthError:
        return None


def git_env():
    return {
        **{
            k: os.environ[k]
            for k in ("PATH", "HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME")
            if k in os.environ
        },
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "https",
        "GH_PROMPT_DISABLED": "1",
        "GH_HOST": "github.com",
    }


def provider():
    auth = probe(["claude"])
    if isinstance(auth, dict):
        if auth.get("loggedIn") is False:
            return "login-required"
        if (
            auth.get("loggedIn") is True
            and auth.get("authMethod") == "claude.ai"
            and auth.get("subscriptionType") in ("pro", "max", "team", "enterprise")
        ):
            return "ready"
    return "unknown"


def status(*, checkout=False):
    login = github_available()
    state = {
        "codex": "unknown",
        "gateway": "unavailable",
        "provider": "unknown",
        "version": None,
        "workspaceReady": False,
        "repositories": [],
        "repositoryBranches": {},
        "canConnect": False,
        "ghAvailable": bool(login),
        "githubLogin": login,
    }
    health = probe(["health"])
    if health is None:
        return state
    if (
        not isinstance(health, dict)
        or type(health.get("coreReady")) is not bool
        or type(health.get("ok")) is not bool
    ):
        state["gateway"] = "incompatible"
        return state
    if not health["ok"] or not health["coreReady"]:
        return state
    state["gateway"] = "ready"
    if not checkout:
        state.update(gateway="ready", provider=provider())
        codex = probe(["codex"])
        if codex in ("ready", "login-required"):
            state["codex"] = codex
        version = probe(["version"])
        if isinstance(version, str) and re.fullmatch(
            r"[0-9]+\.[0-9]+\.[0-9]+(?:-[\w.-]+)?", version
        ):
            state["version"] = version
    agents = probe(["agents"])
    if not isinstance(agents, list) or not all(
        isinstance(a, dict) and type(a.get("isDefault")) is bool for a in agents
    ):
        return state
    paths = [a.get("workspace") for a in agents if a["isDefault"]]
    if paths != [WORKSPACE]:
        return state
    report = probe(["workspace"])
    if (
        isinstance(report, dict)
        and isinstance(report.get("directories"), list)
        and all(
            isinstance(n, str)
            and re.fullmatch(r"[a-z0-9-]{1,39}--[a-z0-9._-]{1,100}", n)
            for n in report["directories"]
        )
    ):
        branches = report.get("branches", {})
        if isinstance(branches, dict):
            state["repositoryBranches"] = {
                k: v
                for k, v in branches.items()
                if k in report["directories"]
                and isinstance(v, str)
                and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", v)
            }
        state.update(
            workspaceReady=True, repositories=report["directories"], canConnect=True
        )
    return state


def fetch(slug, private):
    with tempfile.TemporaryDirectory() as tmp:
        env = git_env()
        if private:
            env.update(environment())
        else:
            env.update(HOME=tmp, XDG_CONFIG_HOME=tmp)

        def git(*args):
            return subprocess.run(
                [
                    "git",
                    "-c",
                    "http.followRedirects=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                env=env,
                timeout=90,
                cwd=tmp,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                check=True,
            ).stdout

        auth = (
            ["-c", "credential.https://github.com.helper=!gh auth git-credential"]
            if private
            else []
        )
        git(
            *auth,
            "clone",
            "--single-branch",
            "--no-tags",
            "--no-checkout",
            "--template=",
            "--",
            "https://github.com/" + slug + ".git",
            "repo",
        )
        tip = git("-C", "repo", "rev-parse", "--verify", "HEAD").decode().strip()
        branch = git("-C", "repo", "symbolic-ref", "--short", "HEAD").decode().strip()
        if not re.fullmatch(r"[0-9a-f]{40}", tip) or not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", branch
        ):
            raise ValueError()
        # Git objects only. No operator configuration or GitHub credentials enter OpenClaw.
        pack = subprocess.run(
            ["git", "-C", "repo", "pack-objects", "--stdout", "--revs"],
            cwd=tmp,
            env=git_env(),
            input=(tip + "\n").encode(),
            timeout=60,
            capture_output=True,
            check=True,
        ).stdout
        if not 0 < len(pack) <= 64 * 1024 * 1024:
            raise ValueError()
        return tip, branch, pack


def selection(body):
    if (
        not isinstance(body, dict)
        or set(body) - {"url", "useGitHubLogin"}
        or not isinstance(body.get("url"), str)
    ):
        raise Problem(400, "Enter a GitHub repository URL.")
    match = REPO.fullmatch(body["url"])
    private = body.get("useGitHubLogin", False)
    if (
        not match
        or match[1].endswith("-")
        or "--" in match[1]
        or match[2] in (".", "..")
        or type(private) is not bool
    ):
        raise Problem(400, "Use https://github.com/owner/repository.")
    slug = "/".join(match.groups()).lower()
    return slug, slug.replace("/", "--"), private


def connect(body, refresh=False):
    slug, folder, private = selection(body)
    state = status(checkout=True)
    if not state["canConnect"]:
        raise Problem(503, "Check the gateway and default workspace before connecting.")
    if not refresh and folder in state["repositories"]:
        raise Problem(409, "This repository folder already exists.")
    if refresh and folder not in state["repositories"]:
        raise Problem(404, "Connect this repository first.")
    if private and not state["ghAvailable"]:
        raise Problem(403, "Sign in to GitHub in Vuoro first.")
    try:
        tip, branch, pack = fetch(slug, private)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Problem(
            422,
            "Could not fetch a supported repository. Check access, branch and size.",
        ) from None
    outcome = probe(["refresh" if refresh else "connect", slug, tip, branch], pack)
    if outcome == {"error": "unsafe"}:
        raise Problem(
            409,
            "Refresh needs a clean default branch with no local commits or untracked files.",
        )
    if outcome == {"error": "exists"}:
        raise Problem(409, "This repository folder already exists.")
    if outcome == {"error": "checkout"}:
        raise Problem(
            422, "Checkout failed. Check repository size, symlinks and submodules."
        )
    if outcome != {"connected": True}:
        raise Problem(
            502,
            "Checkout unconfirmed. Refresh and inspect the workspace before retrying.",
        )
    return {"repository": slug, "folder": folder, "branch": branch}
