"""Run the existing allowlisted operations alongside the gateway as node."""
import json
import os
from pathlib import Path
import socketserver
import subprocess
import urllib.request
import threading
import signal
from contextlib import contextmanager
import broker
from accounts import Accounts
from ci_claude import CIClaude
from models import choose, model_info, CONFIG
from connections import Telegram, enroll_owner

operations = threading.Lock()
lifecycle = threading.Lock()
closing = threading.Event()


def launch():
    return subprocess.Popen(["node", "openclaw.mjs", "gateway", "--bind", "lan", "--port", "18789"])


def shutdown():
    gateway.terminate()
    gateway.wait(timeout=75)


@contextmanager
def offline():
    # Trusted-proxy mode has no shared CLI token. Release the state lock
    # before official account writes, including on an explicit retry.
    global gateway
    with lifecycle:
        if closing.is_set():
            raise ValueError()
        shutdown()
        try:
            yield
        finally:
            if not closing.is_set():
                gateway = launch()


enroll_owner()
telegram = Telegram(offline)
accounts = Accounts(offline, choose)
ci_claude = CIClaude()
gateway = launch()


def terminate(*_):
    closing.set()
    with accounts.lock:
        accounts.key = None
        accounts.stop()
    with ci_claude.lock:
        ci_claude.clear()
    if gateway.poll() is None:
        shutdown()
    raise SystemExit()


signal.signal(signal.SIGTERM, terminate)
signal.signal(signal.SIGINT, terminate)


execute_cli = broker.execute


def execute(args, data=b""):
    # Avoid launching a second OpenClaw process for each readiness request.
    if args == broker.READ + ["health"]:
        with urllib.request.urlopen("http://127.0.0.1:18789/readyz", timeout=5) as response:
            status = json.load(response)
            return {"ok": status.get("ready"), "coreReady": status.get("coreReady")}
    return execute_cli(args, data)


broker.execute = execute


class Request(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.request.settimeout(100)
            if self.rfile.peek(16).startswith(b'["model"]'):
                if self.rfile.readline(32).strip() != b'["model"]':
                    return
                response = model_info(json.loads(CONFIG.read_text()))
            elif self.rfile.peek(16).startswith(b'["ci-account",'):
                line = self.rfile.readline(1025)
                response = ci_claude.request(json.loads(line)) if len(line) <= 1024 else None
            elif self.rfile.peek(16).startswith((b'["account",', b'["telegram",')):
                line = self.rfile.readline(1025)
                handler = telegram if line.startswith(b'["telegram",') else accounts
                response = handler.request(json.loads(line)) if len(line) <= 1024 else None
            else:
                with operations:
                    response = broker.handle(self.rfile)
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
            response = None
        self.wfile.write(json.dumps(response).encode()+b"\n")


path = Path("/broker/operations.sock")
path.unlink(missing_ok=True)
with socketserver.ThreadingUnixStreamServer(str(path), Request) as server:
    path.chmod(0o666)
    server.timeout = 0.5
    server.daemon_threads = True
    while True:
        server.handle_request()
        if lifecycle.acquire(blocking=False):
            try:
                if gateway.poll() is not None:
                    raise SystemExit(1)
            finally:
                lifecycle.release()
