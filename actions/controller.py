"""Provide a single JIT configuration to the worker supervisor on a private socket."""
import json
import base64
import hashlib
import os
from pathlib import Path
import secrets
import socketserver
import threading
import time
import app
import release
import projects
import memory_history

PENDING = Path("pending")
LABELS = ["self-hosted", "linux", "x64", "vuoro-node"]
LEGACY = ".github/workflows/vuoro-ci.yml"
FIXTURE = ".github/workflows/agent-automation-check.yml"
# Exact audited no-inference workflow from Vuoro #69. A changed workflow must
# be reviewed and its digest updated. Never enroll native/model/publisher jobs.
FIXTURE_SHA256 = "07b05697abbee363ff37c3afe226018892d1094d5258f4995a068c9c43264648"
FIXTURE_LABELS = ["self-hosted", "linux", "x64", "vuoro-fixture"]


def audited_fixture(prefix, cfg, run):
    if run.get("path") != FIXTURE or run.get("event") not in ("push","pull_request","workflow_dispatch"):
        return False
    sha=run.get("head_sha","")
    if len(sha)!=40 or any(c not in "0123456789abcdef" for c in sha):
        return False
    try:
        read_token=app.issue(cfg,publish=True)
        file=app.github(prefix+"/contents/"+FIXTURE+"?ref="+sha,read_token)
        return (file.get("type")=="file" and file.get("encoding")=="base64" and
                hashlib.sha256(base64.b64decode(file["content"])).hexdigest()==FIXTURE_SHA256)
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return False



POLICY = Path("/policy/checks")
cursor = 0


def next_job():
    global cursor
    cfg = projects.config()
    repos = list(cfg["projects"].items())
    if not repos:
        return
    # Limit polling traffic per pass and start after the last served repository.
    for _ in range(min(6, len(repos))):
        ident, name = repos[cursor % len(repos)]
        cursor += 1
        try:
            result = enroll(dict(cfg, repo=name, repo_id=int(ident)))
            if result:
                return result
        except Exception:
            print("Runner enrollment failed for a project. Check app access.", flush=True)


def enroll(cfg):
    token = app.issue(cfg)
    prefix = "/repos/" + cfg["repo"]
    repo = app.github(prefix, token)
    if repo["id"] != cfg["repo_id"] or repo["visibility"] != "private":
        return
    pending = PENDING.with_name("pending-" + str(cfg["repo_id"]))
    if cfg.get("repo_id") and PENDING.exists() and cfg["repo_id"] == projects.config().get("repo_id"):
        PENDING.replace(pending)
    if pending.exists():
        ident = int(pending.read_text())
        try:
            app.github(f"{prefix}/actions/runners/{ident}", token, method="DELETE")
        except app.urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        pending.unlink()
    for status in ("queued", "in_progress"):
        runs = app.github(prefix + "/actions/runs?per_page=100&status=" + status, token)
        for run in runs["workflow_runs"]:
            if (run.get("head_repository") or {}).get("id") != repo["id"]:
                continue
            legacy=run.get("event") in ("push","workflow_dispatch") and run.get("path")==LEGACY
            fixture=not legacy and audited_fixture(prefix,cfg,run)
            if not legacy and not fixture:
                continue
            jobs = app.github(prefix + f"/actions/runs/{int(run['id'])}/jobs?per_page=100", token)
            for job in jobs["jobs"]:
                labels = {x.lower() for x in job["labels"]}
                allowed = FIXTURE_LABELS if fixture else LABELS
                target = "vuoro-fixture" if fixture else "vuoro-node"
                if job["status"] != "queued" or target not in labels or not labels.issubset(allowed):
                    continue
                if fixture and job.get("name")!="no-inference-fixture":
                    continue
                if projects.config()["projects"].get(str(repo["id"])) != cfg["repo"]:
                    return
                data = dict(name="vuoro-"+secrets.token_hex(10), runner_group_id=1,
                            labels=allowed, work_folder="_work")
                result = app.github(prefix + "/actions/runners/generate-jitconfig", token, data)
                pending.write_text(str(int(result["runner"]["id"])))
                profile = [] if fixture else cfg.get("profiles", {}).get(str(repo["id"]), ["node"])
                POLICY.write_text(" ".join(profile))
                return result["encoded_jit_config"], dict(repo=cfg["repo"], runner=data["name"]), assignment(prefix, token, data["name"], run)


def assignment(prefix, token, runner, candidate):
    # GitHub can assign any matching job from the repository's queue.
    def resolve(finished):
        path = prefix + "/actions/runs"
        runs = app.github(path + "?per_page=50&status=in_progress", token)["workflow_runs"]
        if finished:
            runs += app.github(path + "?per_page=25&status=completed", token)["workflow_runs"]
        seen = set()
        for run in [candidate, *runs]:
            ident = int(run["id"])
            if ident in seen or run["path"] not in (LEGACY,FIXTURE):
                continue
            seen.add(ident)
            jobs = app.github(f"{path}/{ident}/jobs?per_page=100", token)["jobs"]
            for job in jobs:
                if job.get("runner_name") == runner and (run["path"]==LEGACY or job.get("name")=="no-inference-fixture"):
                    return dict(run=ident, number=int(run["run_number"]),
                                attempt=int(job["run_attempt"]), job=int(job["id"]))
            if len(seen) >= 8:
                break
    return resolve


class JIT(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            POLICY.unlink(missing_ok=True)
            config = next_job()
            if config:
                encoded, job, resolve = config
                self.wfile.write(encoded.encode() + b"\n")
                self.connection.settimeout(60)
                memory_history.monitor(self.rfile, job, resolve)
        except Exception:
            print("Runner enrollment failed. Check GitHub App installation and permissions.", flush=True)


class ActionsHandler(app.Handler):
    def reply(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        host = Path("/settings/host").read_text().strip()
        if self.headers.get("Host") != host:
            return self.page("Invalid host", 403)
        path, _, query = self.path.partition("?")
        cfg = projects.config()
        if self.command == "GET":
            if path == "/actions/memory":
                return self.page(memory_history.page())
            if path == "/actions/installed":
                projects.install(cfg, app.urllib.parse.parse_qs(query))
                return self.redirect("/#repositories")
            if path == "/actions/status":
                installed = cfg.get("installation")
                return self.reply({"installed":bool(installed), "repos":projects.inventory(cfg),
                    "manage":f"https://github.com/settings/installations/{int(installed)}" if installed else "/actions/"})
            if path in ("/actions/", "/actions/converted") and not cfg.get("installation"):
                return super().route()
            return self.redirect("/#repositories")
        if (path != "/actions/ci" or self.headers.get_all("Origin") != ["https://" + host]
                or self.headers.get_all("X-Vuoro-Request") != ["1"]
                or self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers):
            return self.reply({"error":"Invalid request"},403)
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes)!=1 or not sizes[0].isdigit() or not 0<int(sizes[0])<=200:
            return self.reply({"error":"Invalid request"},400)
        data = json.loads(self.rfile.read(int(sizes[0])))
        try:
            self.reply(projects.change(cfg, data["id"], data["action"]))
        except projects.Problem as exc:
            self.reply({"error":str(exc)},422)
        except Exception:
            self.reply({"error":"GitHub could not apply this change. Check app access and branch rules."},422)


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
         socketserver.UnixStreamServer(str(app.SOCKET), ActionsHandler) as server:
        app.SOCKET.chmod(0o666)
        threading.Thread(target=jit.serve_forever, daemon=True).start()
        threading.Thread(target=publish, daemon=True).start()
        server.serve_forever()
