"""Publish a single static page only after CI succeeds on current default branch."""
import base64
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from app import CONFIG, WORKFLOW, github, issue

SITE = Path("/var/lib/vuoro-site")


def publish(cfg):
    if not cfg.get("publish") or not cfg.get("enabled"):
        return
    token = issue(cfg, publish=True)
    prefix = "/repos/" + cfg["repo"]

    def get(path):
        return github(prefix + path, token)

    repo = get("")
    if repo["id"] != cfg["repo_id"] or repo["visibility"] != "private":
        return
    branch = quote(repo["default_branch"], safe="")
    head = get("/commits/" + branch)["sha"]
    if not re.fullmatch("[0-9a-f]{40}", head):
        return
    receipt = SITE / "revision"
    if receipt.exists() and receipt.read_text() == head:
        return
    runs = get("/actions/workflows/vuoro-ci.yml/runs?event=push&branch=" + branch +
               "&head_sha=" + head + "&per_page=1")["workflow_runs"]
    if not runs:
        return
    run = runs[0]
    if (run["head_sha"] != head or run["head_repository"]["id"] != repo["id"] or
            run["event"] != "push" or run["head_branch"] != repo["default_branch"] or
            run["conclusion"] != "success"):
        return

    def read(path):
        file = get("/contents/" + path + "?ref=" + head)
        if file["type"] != "file" or file["encoding"] != "base64" or file["size"] > 524288:
            raise ValueError("Expected a small file")
        return base64.b64decode(file["content"])

    if read(".github/workflows/vuoro-ci.yml") != WORKFLOW.read_bytes():
        return
    content = read("public/index.html")
    if not content or get("/commits/" + branch)["sha"] != head:
        return
    temp = SITE / "next"
    temp.write_bytes(content)
    temp.chmod(0o640)
    temp.replace(SITE / "index.html")
    receipt.write_text(head)


if __name__ == "__main__":
    os.umask(0o077)
    if CONFIG.exists():
        publish(json.loads(CONFIG.read_text()))
