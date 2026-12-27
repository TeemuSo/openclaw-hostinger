"""HTTPS authentication terminates at the trusted Caddy proxy. No TCP listener."""

import json
import os
import re
import socket
import socketserver
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from secrets import token_hex
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

import adapter
from github_device import AuthError, device

HOST = ""
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}


class JobQueue:
    """One checkout at a time. Never replay a transfer after service interruption."""

    def __init__(self, journal=None):
        self.lock = Lock()
        self.journal = journal
        self.jobs = []
        self.waiting = []
        self.worker = None
        if journal and journal.exists():
            self.jobs = json.loads(journal.read_text())[-70:]
            for job in self.jobs:
                if job["state"] in ("running", "queued"):
                    job.update(
                        state="failed",
                        error="Service restarted. Check the workspace before retrying.",
                    )
            self.save()

    def save(self):
        if self.journal:
            temp = self.journal.with_suffix(".tmp")
            temp.write_text(json.dumps(self.jobs))
            temp.replace(self.journal)

    def list(self):
        with self.lock:
            return [j.copy() for j in self.jobs]

    def submit(self, body, refresh):
        slug, folder, _ = adapter.selection(body)
        with self.lock:
            active = [j for j in self.jobs if j["state"] in ("queued", "running")]
            for job in active:
                if job["folder"] == folder:
                    return job.copy()
            if len(active) >= 20:
                raise adapter.Problem(
                    429,
                    "Twenty repositories are waiting. Try again after a copy finishes.",
                )
            job = {
                "id": token_hex(12),
                "repository": slug,
                "folder": folder,
                "operation": "refresh" if refresh else "connect",
                "state": "queued",
                "error": None,
                "branch": None,
            }
            previous = self.jobs
            self.jobs = [j for j in self.jobs if j not in active][-50:] + active + [job]
            try:
                self.save()
            except OSError:
                self.jobs = previous
                raise adapter.Problem(
                    503, "Could not record this request. Check server storage."
                ) from None
            self.waiting.append((job, body.copy(), refresh))
            if self.worker is None:
                self.worker = Thread(target=self.run, daemon=True)
                self.worker.start()
            return job.copy()

    def run(self):
        while True:
            with self.lock:
                if not self.waiting:
                    self.worker = None
                    return
                job, body, refresh = self.waiting.pop(0)
                job.update(state="running")
                try:
                    self.save()
                except OSError:
                    job.update(
                        state="failed",
                        error="Storage unavailable. No checkout attempted.",
                    )
                    continue
            try:
                result = adapter.connect(body, refresh=refresh)
                update = {"state": "done", "branch": result["branch"]}
            except adapter.Problem as error:
                update = {"state": "failed", "error": str(error)}
            except Exception:  # noqa: BLE001 - isolate each job and redact external errors
                update = {
                    "state": "failed",
                    "error": "Transfer unconfirmed. Inspect the workspace before retrying.",
                }
            with self.lock:
                job.update(update)
                try:
                    self.save()
                except OSError:
                    job.update(
                        state="failed",
                        error="Could not record completion. Check the workspace before retrying.",
                    )


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    operator_lock = Lock()

    def log_message(self, *_):
        pass

    def send(self, code, body, content_type="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def request_ok(self):
        return (
            self.headers.get_all("Host") == [HOST]
            and self.headers.get_all("X-Vuoro-User") == ["owner"]
            and self.headers.get_all("X-Forwarded-Proto") == ["https"]
            and "Authorization" not in self.headers
            and (
                self.headers.get_all("Origin") == ["https://" + HOST]
                or (self.command == "GET" and "Origin" not in self.headers)
            )
        )

    def handle_route(self):
        if not self.request_ok():
            return self.send(403, {"error": "Authenticated operator request required."})
        if self.command == "GET" and self.path in STATIC:
            name, mime = STATIC[self.path]
            return self.send(
                200, (Path(__file__).parent / "public" / name).read_bytes(), mime
            )
        if self.headers.get_all("X-Vuoro-Request") != ["1"]:
            return self.send(403, {"error": "Operator request required."})
        if self.command == "GET" and self.path == "/api/jobs":
            return self.send(200, {"jobs": self.server.jobs.list()})
        if self.command == "GET" and self.path == "/api/status":
            with self.server.status_lock:
                return self.api()
        with self.operator_lock:
            try:
                return self.api()
            except AuthError as error:
                return self.send(422, {"error": str(error)})

    def api(self):
        if self.command == "GET" and self.path == "/api/status":
            return self.send(
                200, dict(adapter.status(), openclawUrl="https://chat." + HOST)
            )
        if self.command == "GET" and self.path == "/api/github":
            return self.send(200, device.state())
        if self.command == "GET" and self.path.split("?", 1)[0] == "/api/github/repos":
            query = parse_qs(urlsplit(self.path).query)
            page = query.get("page", ["1"])[0]
            term = query.get("q", [""])[0]
            if not re.fullmatch(r"[1-9][0-9]{0,2}", page) or len(term) > 150:
                return self.send(400, {"error": "Invalid repository search."})
            return self.send(200, device.repositories(int(page), term))
        if self.command == "POST" and self.path in (
            "/api/repositories",
            "/api/repositories/refresh",
            "/api/github/login",
            "/api/github/logout",
            "/api/github/cancel",
        ):
            length = self.headers.get("Content-Length", "")
            if (
                self.headers.get_content_type() != "application/json"
                or "Transfer-Encoding" in self.headers
                or not re.fullmatch(r"[1-9][0-9]{0,3}", length)
                or int(length) > 1024
            ):
                return self.send(400, {"error": "Expected a short JSON request."})
            try:
                body = json.loads(self.rfile.read(int(length)))
            except ValueError:
                return self.send(400, {"error": "Invalid JSON."})
            try:
                if self.path.startswith("/api/github/"):
                    if body != {}:
                        return self.send(400, {"error": "Unexpected input."})
                    if self.path.endswith("/logout") and any(
                        j["state"] in ("queued", "running")
                        for j in self.server.jobs.list()
                    ):
                        return self.send(
                            409,
                            {
                                "error": "Wait for repository transfers to finish before disconnecting."
                            },
                        )
                    if self.path.endswith("/cancel"):
                        return self.send(200, device.cancel())
                    return self.send(
                        200,
                        device.start()
                        if self.path.endswith("/login")
                        else device.logout(),
                    )
                refresh = self.path.endswith("/refresh")
                return self.send(202, {"job": self.server.jobs.submit(body, refresh)})
            except adapter.Problem as error:
                return self.send(error.status, {"error": str(error)})
        return self.send(404, {"error": "Unknown endpoint."})

    do_GET = do_POST = handle_route


class OperatorServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, listener, journal=None):
        self.jobs = JobQueue(journal)
        self.status_lock = Lock()
        if listener.family != socket.AF_UNIX or listener.type != socket.SOCK_STREAM:
            raise RuntimeError("Expected a listening Unix socket")
        super().__init__(listener.getsockname(), Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = listener


def main():
    if (
        os.environ.get("LISTEN_PID") != str(os.getpid())
        or os.environ.get("LISTEN_FDS") != "1"
    ):
        raise RuntimeError("Start this service using the protected systemd socket.")
    with OperatorServer(
        socket.socket(fileno=3), Path.home() / "transfers.json"
    ) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
