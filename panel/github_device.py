"""Owner-only GitHub CLI device login. Callers hold the HTTP operator lock."""

import json
import os
import re
import selectors
import subprocess
import time
from pathlib import Path

DEVICE_URL = "https://github.com/login/device"
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")


class AuthError(Exception):
    pass


def environment():
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "GH_CONFIG_DIR": str(Path.home() / ".config/gh"),
        "GH_HOST": "github.com",
        "GH_PROMPT_DISABLED": "1",
        "GH_BROWSER": "/bin/false",
        "GH_NO_UPDATE_NOTIFIER": "1",
        "GH_NO_EXTENSION_UPDATE_NOTIFIER": "1",
        "NO_COLOR": "1",
        "LC_ALL": "C.UTF-8",
    }


def api(endpoint):
    try:
        proc = subprocess.run(
            ["gh", "api", "--hostname", "github.com", endpoint],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            check=True,
            env=environment(),
        )
        return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise AuthError(
            "GitHub did not confirm access. Check your connection or sign in again."
        ) from None


class Device:
    def __init__(self):
        self.proc = None
        self.code = None
        self.deadline = 0
        self.cache = None

    def stop(self):
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.proc.stdout.close()
        self.proc = None
        self.code = None
        self.cache = None

    def login(self):
        if not (Path(environment()["GH_CONFIG_DIR"]) / "hosts.yml").is_file():
            return None
        user = api("user")
        if (
            not isinstance(user, dict)
            or not isinstance(user.get("login"), str)
            or not LOGIN.fullmatch(user["login"])
        ):
            raise AuthError("GitHub did not confirm the connected account.")
        return user["login"]

    def state(self):
        error = None
        login = None
        if self.proc and (
            self.proc.poll() is not None or time.monotonic() > self.deadline
        ):
            success = self.proc.returncode == 0
            self.stop()
            if not success:
                error = "Sign-in stopped or expired. Start a new sign-in."
        if not self.proc:
            try:
                login = self.login()
            except AuthError as exc:
                error = str(exc)
        return {
            "login": login,
            "pending": bool(self.proc),
            "code": self.code,
            "verificationUrl": DEVICE_URL if self.code else None,
            "error": error,
        }

    def start(self):
        state = self.state()
        if state["login"] or self.proc:
            return state
        try:
            self.proc = subprocess.Popen(
                [
                    "gh",
                    "auth",
                    "login",
                    "--web",
                    "--hostname",
                    "github.com",
                    "--git-protocol",
                    "https",
                    "--skip-ssh-key",
                    "--insecure-storage",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=environment(),
                cwd=Path.home(),
            )
            deadline = time.monotonic() + 18
            output = b""
            with selectors.DefaultSelector() as selector:
                selector.register(self.proc.stdout, selectors.EVENT_READ)
                while len(output) < 16384 and selector.select(
                    max(0, deadline - time.monotonic())
                ):
                    block = os.read(self.proc.stdout.fileno(), 4096)
                    if not block:
                        break
                    output += block
                    found = re.search(
                        rb"one-time code: ([A-Z0-9]{4}-[A-Z0-9]{4})\s", output
                    )
                    if found and DEVICE_URL.encode() in output:
                        self.code = found[1].decode()
                        self.deadline = time.monotonic() + 900
                        return self.state()
        except OSError:
            pass
        self.stop()
        raise AuthError("Could not start GitHub sign-in. Please retry.")

    def cancel(self):
        if (
            self.proc
            and self.proc.poll() is None
            and not (Path(environment()["GH_CONFIG_DIR"]) / "hosts.yml").exists()
        ):
            self.stop()
        return self.state()

    def logout(self):
        self.stop()
        # This is a dedicated single-owner CLI config. No other user's files are removed.
        hosts = Path(environment()["GH_CONFIG_DIR"]) / "hosts.yml"
        try:
            hosts.unlink(missing_ok=True)
        except OSError:
            raise AuthError("Could not disconnect GitHub.") from None
        return self.state()

    def repositories(self, page, query):
        login = self.login()
        if not login:
            raise AuthError("Sign in to GitHub first.")
        if not self.cache or self.cache[0] != login or time.monotonic() > self.cache[1]:
            items = []
            for number in range(1, 31):
                rows = api(
                    f"user/repos?visibility=all&affiliation=owner,collaborator,organization_member&sort=pushed&per_page=100&page={number}"
                )
                if not isinstance(rows, list):
                    raise AuthError("GitHub repository listing failed.")
                for row in rows:
                    if (
                        not isinstance(row, dict)
                        or not isinstance(row.get("full_name"), str)
                        or not REPOSITORY.fullmatch(row["full_name"])
                    ):
                        continue
                    if type(row.get("private")) is not bool or not isinstance(
                        row.get("default_branch"), str
                    ):
                        continue
                    items.append(
                        {
                            "name": row["full_name"],
                            "private": row["private"],
                            "branch": row["default_branch"],
                        }
                    )
                if len(rows) < 100:
                    break
            self.cache = (login, time.monotonic() + 45, items)
        results = [r for r in self.cache[2] if query.lower() in r["name"].lower()]
        return {
            "repositories": results[(page - 1) * 25 : page * 25],
            "hasMore": len(results) > page * 25,
        }


device = Device()
