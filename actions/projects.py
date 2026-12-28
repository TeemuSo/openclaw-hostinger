"""GitHub App installation inventory and explicit, reversible per-repository CI."""
import base64
import json
import re
import secrets
import urllib.error

import app

PATH = "/contents/.github/workflows/vuoro-ci.yml"
NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")
PYTHON = """      - name: Install verified uv and run locked Python checks
        run: |
          curl -fsSL --retry 3 https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz -o "$RUNNER_TEMP/uv.tgz"
          echo "5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9  $RUNNER_TEMP/uv.tgz" | sha256sum -c -
          tar -xzf "$RUNNER_TEMP/uv.tgz" --strip-components=1 -C "$RUNNER_TEMP" uv-x86_64-unknown-linux-gnu/uv
          export PATH="$RUNNER_TEMP:$PATH"
          uv sync --locked
          uv run --no-sync ruff check .
          uv run --no-sync ruff format --check .
          uv run --no-sync pytest
"""
NODE = """      - name: Install locked Node dependencies
        run: |
          git config --global user.name "CI"
          git config --global user.email "ci@example.invalid"
          npm ci --no-audit --no-fund
          npm cache clean --force
      - name: Check types, test and build
        run: |
          npm run typecheck --if-present
          npm test --if-present
          npm run build --if-present
"""
CHECK = """      - name: Run repository checks
        run: bash ./check.sh
"""


class Problem(ValueError):
    pass


def config():
    cfg = json.loads(app.CONFIG.read_text()) if app.CONFIG.exists() else {}
    if "projects" not in cfg:
        cfg["projects"] = {}
        if cfg.get("enabled") and cfg.get("repo_id"):
            cfg["projects"][str(cfg["repo_id"])] = cfg["repo"]
    return cfg


def inventory(cfg):
    if not cfg.get("installation"):
        return []
    # Discover only installed repositories. Administrative tokens are never used for listing.
    token = app.issue({k:v for k,v in cfg.items() if k != "repo_id"}, publish=True)
    result = []
    for page in range(1, 101):
        data = app.github(f"/installation/repositories?per_page=100&page={page}", token)
        for repo in data["repositories"]:
            if (repo.get("private") and repo.get("visibility") == "private"
                    and not repo.get("archived") and NAME.fullmatch(repo["full_name"])):
                ident = str(repo["id"])
                result.append(dict(id=ident, name=repo["full_name"],
                                   enabled=cfg["projects"].get(ident) == repo["full_name"]))
        if page * 100 >= data["total_count"]:
            break
    return result


def read(prefix, path, token):
    try:
        return app.github(prefix + "/contents/" + path, token)
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise
        return None


def filespec(profile):
    header = app.WORKFLOW.read_text().split("      - name: Build and test Node project")[0]
    return (header + (CHECK if "check" in profile else "") + (NODE if "node" in profile else "") + (PYTHON if "python" in profile else "")).encode()


def change(cfg, ident, action):
    repo = next((r for r in inventory(cfg) if r["id"] == ident), None)
    if not repo:
        raise Problem("Select this private repository in GitHub first.")
    scoped = dict(cfg, repo=repo["name"], repo_id=int(ident))
    token = app.issue(scoped, setup=action != "preview", publish=action == "preview")
    prefix = "/repos/" + repo["name"]
    actual = app.github(prefix, token)
    if (actual["id"] != int(ident) or actual["full_name"] != repo["name"]
            or actual["visibility"] != "private" or actual.get("archived")):
        raise Problem("Repository access changed. Refresh before continuing.")
    current = read(prefix, ".github/workflows/vuoro-ci.yml", token)
    old = base64.b64decode(current["content"]) if current and current.get("type") == "file" else None
    managed = [filespec(p) for p in ("node","check","node-check","python","node-python","check-python","check-node-python")] + [app.WORKFLOW.read_bytes()]
    if current and old not in managed:
        raise Problem("A custom vuoro-ci.yml already exists. It was left unchanged.")
    if action == "disable":
        if not repo["enabled"]:
            raise Problem("Refresh the repository list first.")
        if current:
            app.github(prefix + PATH, token, {"message":"Disable Vuoro CI", "sha":current["sha"]}, "DELETE")
        cfg["projects"].pop(ident)
        cfg.get("profiles", {}).pop(ident, None)
        if cfg.get("repo_id") == int(ident):
            cfg.update(enabled=False, publish=False)
        app.save(cfg)
        return {"enabled":False}
    tree = app.github(prefix + "/contents", token)
    names = {item["name"] for item in tree if item["type"] == "file"}
    profile = []
    if "check.sh" in names:
        profile.append("check")
    if {"package.json","package-lock.json"} <= names:
        profile.append("node")
    if {"uv.lock","pyproject.toml"} <= names:
        profile.append("python")
    if not profile:
        raise Problem("No check.sh, uv project or npm lockfile at the repository root. No workflow added.")
    workflow = filespec(profile)
    if current and old != workflow and not repo["enabled"]:
        raise Problem("This repository already has a different workflow at vuoro-ci.yml.")
    if action == "preview":
        return {"checks":profile, "branch":actual["default_branch"], "name":repo["name"]}
    if action != "enable-" + "-".join(profile):
        raise Problem("The available checks changed. Review them again.")
    if not current:
        app.github(prefix + PATH, token, {"message":"Enable Vuoro CI", "content":base64.b64encode(workflow).decode()}, "PUT")
    cfg["projects"][ident] = repo["name"]
    cfg.setdefault("profiles", {})[ident] = profile
    app.save(cfg)
    return {"enabled":True}


def install(cfg, params):
    if (not cfg.get("pem") or not cfg.get("state") or params.get("state") != [cfg["state"]]
            or cfg.get("installation")):
        raise Problem("Installation link expired. Return to your repository list.")
    cfg["installation"] = int(params["installation_id"][0])
    inventory(cfg)
    cfg["state"] = secrets.token_hex(24)
    app.save(cfg)
