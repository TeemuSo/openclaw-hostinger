"""Bounded owner-initiated logins. Only the official CLIs handle tokens."""
from contextlib import nullcontext
import os
import pty
import re
import select
import signal
import subprocess
import threading
import time
import termios

CLAUDE = ["claude", "auth", "login", "--claudeai"]
LOGIN = ["node", "openclaw.mjs", "models", "auth", "login", "--provider"]
CODEX = LOGIN + ["openai", "--device-code"]
REGISTER = LOGIN + ["anthropic", "--method", "cli"]
DEVICE = "https://auth.openai.com/codex/device"
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
CODE = re.compile(r"[A-Za-z0-9._~-]{6,320}#[A-Za-z0-9._~-]{6,320}")
ACTIVE = {"starting", "authorize", "verifying", "linking"}


def challenge(provider, output):
    text = ANSI.sub("", output)
    if provider == "claude":
        match = re.search(r"https://claude\.ai/oauth/authorize\?[A-Za-z0-9_~.%=&+/-]{16,4096}(?=\s)", text)
        if match and "Paste code" in text:
            return dict(url=match[0])
    elif provider == "codex" and DEVICE in text:
        code = re.search(r"(?<![A-Z0-9])(?:[A-Z0-9]{4}-[A-Z0-9]{4}|[A-Z0-9]{5}-[A-Z0-9]{4}|[A-Z0-9]{4}-[A-Z0-9]{5}|[0-9]{9})(?![A-Z0-9])", text.split(DEVICE, 1)[1])
        if code:
            return dict(url=DEVICE, code=code[0])
    return None


class Accounts:
    def __init__(self, offline=nullcontext, select_model=None):
        self.select_model = select_model
        self.offline = offline
        self.lock = threading.RLock()
        self.state = {"phase": "idle"}
        self.key = None
        self.process = None

    def request(self, args):
        if len(args) != 5 or not all(isinstance(v, str) for v in args):
            return None
        _, provider, action, key, code = args
        if provider not in ("claude", "codex") or not re.fullmatch("[a-f0-9]{32}", key):
            return None
        with self.lock:
            if action in ("start", "link", "default") and not code:
                if action == "link" and provider != "claude":
                    return None
                if self.state["phase"] in ACTIVE:
                    return self.state.copy() if self.key == key else {"phase": "busy"}
                self.key, self.provider = key, provider
                self.state = {"phase": "linking" if action != "start" else "starting"}
                threading.Thread(target=self.run, args=(key, provider, action), daemon=True).start()
            elif self.key != key or self.provider != provider:
                return {"phase": "expired"}
            elif action == "cancel":
                self.stop()
                self.state = {"phase": "cancelled"}
                self.key = None
            elif action == "submit":
                if provider != "claude" or self.state["phase"] != "authorize" or not CODE.fullmatch(code):
                    return {"phase": "invalid"}
                self.state = {"phase": "verifying"}
                try:
                    self.process.stdin.write((code + "\n").encode())
                    self.process.stdin.flush()
                except (OSError, ValueError):
                    self.stop()
                    self.state = {"phase": "failed"}
            elif action != "poll" or code:
                return None
            return self.state.copy()

    def stop(self):
        if self.process and self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def save_model(self, key, provider, replace=False):
        with self.lock:
            if key != self.key:
                raise ValueError()
            if self.select_model:
                self.select_model(provider, replace=replace)

    def run(self, key, provider, action):
        phase = "failed"
        try:
            if action == "default":
                with self.offline():
                    if provider == "claude":
                        self.command(key, REGISTER, None, 120)
                    self.save_model(key, provider, replace=True)
                phase = "complete"
                return
            if action == "start":
                if provider == "claude":
                    self.command(key, CLAUDE, provider, 600)
                else:
                    with self.offline():
                        self.command(key, CODEX, provider, 600)
                        self.save_model(key, provider)
            if provider == "claude":
                with self.lock:
                    if self.key != key:
                        return
                    self.state = {"phase": "linking"}
                phase = "unlinked"
                with self.offline():
                    self.command(key, REGISTER, None, 120)
                    self.save_model(key, provider)
            phase = "complete"
        except TimeoutError:
            phase = "expired"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                if self.key == key:
                    self.state = {"phase": phase}
                    self.process = None

    def command(self, key, argv, provider, timeout):
        # OpenClaw requires a TTY. Claude's official login accepts a code on stdin.
        master = slave = child = None
        try:
            if argv != CLAUDE:
                master, slave = pty.openpty()
                termios.tcsetwinsize(slave, (40, 200))
            with self.lock:
                if self.key != key:
                    raise ValueError()
                child = self.process = subprocess.Popen(
                    argv, stdin=slave if slave is not None else subprocess.PIPE,
                    stdout=slave if slave is not None else subprocess.PIPE, stderr=subprocess.STDOUT,
                    start_new_session=True, env=dict(os.environ, BROWSER="/bin/false", NO_COLOR="1"))
            if slave is not None:
                os.close(slave)
                slave = None
            fd = master if master is not None else child.stdout.fileno()
            deadline = time.monotonic() + timeout
            output = ""
            while child.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError()
                if not select.select([fd], [], [], 0.4)[0]:
                    continue
                try:
                    chunk = os.read(fd, 8192)
                except OSError:
                    break
                if not chunk:
                    break
                if provider:
                    output = (output + chunk.decode(errors="ignore"))[-16384:]
                    info = challenge(provider, output)
                    if info:
                        with self.lock:
                            if self.key == key and self.state["phase"] == "starting":
                                self.state = dict(phase="authorize", **info)
                        provider, output = None, ""
            if child.wait(timeout=5):
                raise ValueError()
        finally:
            if child is not None:
                with self.lock:
                    if child is self.process:
                        self.stop()
                child.wait(timeout=5)
                for stream in (child.stdout, child.stdin):
                    if stream:
                        stream.close()
            for fd in (master, slave):
                if fd is not None:
                    os.close(fd)
