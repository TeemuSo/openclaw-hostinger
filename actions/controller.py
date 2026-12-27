"""Provide a single JIT configuration to the worker supervisor on a private socket."""
import json
import os
from pathlib import Path
import secrets
import socketserver
import threading
import time
import app
import release

PENDING = Path("pending")
LABELS = ["self-hosted", "linux", "x64", "vuoro-node"]


def next_job():
    if not app.CONFIG.exists():
        return
    cfg = json.loads(app.CONFIG.read_text())
    if not cfg.get("enabled"):
        return
    token = app.issue(cfg)
    prefix = "/repos/" + cfg["repo"]
    repo = app.github(prefix, token)
    if repo["id"] != cfg["repo_id"] or repo["visibility"] != "private":
        return
    if PENDING.exists():
        ident = int(PENDING.read_text())
        try:
            app.github(f"{prefix}/actions/runners/{ident}", token, method="DELETE")
        except app.urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        PENDING.unlink()
    for status in ("queued", "in_progress"):
        runs = app.github(prefix + "/actions/runs?per_page=100&status=" + status, token)
        for run in runs["workflow_runs"]:
            if (run.get("head_repository") or {}).get("id") != repo["id"]:
                continue
            jobs = app.github(prefix + f"/actions/runs/{int(run['id'])}/jobs?per_page=100", token)
            for job in jobs["jobs"]:
                labels = {x.lower() for x in job["labels"]}
                if job["status"] != "queued" or "vuoro-node" not in labels or not labels.issubset(LABELS):
                    continue
                data = dict(name="vuoro-"+secrets.token_hex(10), runner_group_id=1,
                            labels=LABELS, work_folder="_work")
                result = app.github(prefix + "/actions/runners/generate-jitconfig", token, data)
                PENDING.write_text(str(int(result["runner"]["id"])))
                return result["encoded_jit_config"]


class JIT(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            config = next_job()
            if config:
                self.wfile.write(config.encode() + b"\n")
        except Exception:
            print("Runner enrollment failed. Check GitHub App installation and permissions.", flush=True)


def publish():
    while True:
        try:
            if app.CONFIG.exists():
                release.publish(json.loads(app.CONFIG.read_text()))
        except Exception:
            print("Static release check failed.", flush=True)
        time.sleep(120)


if __name__ == "__main__":
    os.umask(0o077)
    for path in [app.SOCKET, Path("/jit/enroll")]:
        path.unlink(missing_ok=True)
    with socketserver.UnixStreamServer("/jit/enroll", JIT) as jit, \
         socketserver.UnixStreamServer(str(app.SOCKET), app.Handler) as server:
        app.SOCKET.chmod(0o666)
        threading.Thread(target=jit.serve_forever, daemon=True).start()
        threading.Thread(target=publish, daemon=True).start()
        server.serve_forever()
