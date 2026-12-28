"""Owner-only GitHub App manifest enrollment. No Docker or root access."""
import base64
import html
import json
import os
import re
import secrets
import socketserver
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import jwt

CONFIG = Path("config.json")
SOCKET = Path("/run/vuoro-app/http.sock")
WORKFLOW = Path(__file__).with_name("ci.yml")
PERMISSIONS = {"administration": "write", "actions": "read",
               "contents": "write", "workflows": "write"}


def save(data):
    temp = CONFIG.with_suffix(".new")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    temp.replace(CONFIG)


def github(path, token=None, data=None, method=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "vuoro-setup"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None if data is None else json.dumps(data).encode()
    if body:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request("https://api.github.com" + path, body, headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return None if resp.status == 204 else json.load(resp)


def issue(cfg, setup=False, publish=False):
    now = int(time.time())
    signed = jwt.encode({"iat": now-60, "exp": now+480, "iss": str(cfg["id"])},
                        cfg["pem"], algorithm="RS256")
    permissions = PERMISSIONS if setup else {"administration": "write", "actions": "read"}
    if publish:
        permissions = {"contents": "read", "actions": "read"}
    data = {"permissions": permissions}
    if "repo_id" in cfg:
        data["repository_ids"] = [cfg["repo_id"]]
    return github(f"/app/installations/{int(cfg['installation'])}/access_tokens",
                  signed, data)["token"]


def selected(token):
    result = github("/installation/repositories?per_page=2", token)
    if result["total_count"] != 1:
        raise ValueError("Choose exactly one repository")
    repo = result["repositories"][0]
    if not repo["private"] or repo["visibility"] != "private" or not re.fullmatch(
            r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repo["full_name"]):
        raise ValueError("Use one private repository")
    return repo


def enable(cfg):
    token = issue(cfg, True)
    repo = selected(token)
    if repo["id"] != cfg["repo_id"] or repo["full_name"] != cfg["repo"]:
        raise ValueError("Repository changed")
    path = "/repos/" + repo["full_name"] + "/contents/.github/workflows/vuoro-ci.yml"
    content = base64.b64encode(WORKFLOW.read_bytes()).decode()
    # Omitting sha prevents overwriting a user's workflow.
    try:
        github(path, token, {"message": "Enable Vuoro isolated CI", "content": content}, "PUT")
    except urllib.error.HTTPError as err:
        if err.code not in (409, 422) or base64.b64decode(
                github(path, token)["content"]) != WORKFLOW.read_bytes():
            raise
    cfg["enabled"] = True
    save(cfg)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # The manifest callback contains a one-time code.

    def page(self, content, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://github.com; base-uri 'none'")
        self.end_headers()
        self.wfile.write(('<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Vuoro · GitHub Actions</title><style>body{max-width:32rem;margin:10vh auto;'
            'padding:24px;font:17px/1.55 system-ui;color:#17483c;background:#f3f5ef}'
            'button{padding:14px;background:#17483c;color:white;font:inherit;border:none;'
            'border-radius:9px;cursor:pointer}a{color:inherit}</style><a href="/">← Workspace</a>'
            '<h1>GitHub Actions</h1>' + content).encode())

    def redirect(self, url):
        self.send_response(303)
        self.send_header("Location", url)
        self.end_headers()

    def route(self):
        host = Path("/settings/host").read_text().strip()
        origin = "https://" + host
        if self.headers.get("Host") != host:
            return self.page("Invalid host", 403)
        cfg = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
        path, _, query = self.path.partition("?")
        params = urllib.parse.parse_qs(query)
        if self.command == "POST":
            if path != "/actions/enable" or self.headers.get("Origin") != origin or not cfg.get("repo"):
                return self.page("Invalid request", 403)
            if int(self.headers.get("Content-Length", "0")) > 100:
                return self.page("Invalid request", 400)
            cfg["publish"] = self.rfile.read(int(self.headers.get("Content-Length", "0"))) == b"publish=yes"
            if not cfg.get("enabled"):
                enable(cfg)
            return self.redirect("/actions/")
        if not cfg:
            cfg = {"state": secrets.token_hex(24)}
            save(cfg)
        state = cfg["state"]
        if path == "/actions/converted" and "pem" not in cfg:
            if params.get("state") != [state]:
                return self.page("Expired request", 403)
            code = params["code"][0]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", code):
                return self.page("Invalid code", 403)
            app = github("/app-manifests/" + code + "/conversions", data={})
            cfg.update({key: app[key] for key in ("id", "pem", "slug")})
            save(cfg)
            return self.redirect("/actions/")
        if path == "/actions/installed" and "repo" not in cfg:
            if params.get("state") != [state]:
                return self.page("Expired installation. Return to GitHub Actions and try again.", 403)
            cfg["installation"] = int(params["installation_id"][0])
            repo = selected(issue(cfg, True))
            cfg.update(repo=repo["full_name"], repo_id=repo["id"])
            save(cfg)
            return self.redirect("/actions/")
        if "pem" not in cfg:
            manifest = dict(name="Vuoro-" + state[:12], url=origin, public=False,
                hook_attributes={"url": origin+"/actions/webhook", "active": False}, default_permissions=PERMISSIONS,
                redirect_url=origin+"/actions/converted", setup_url=origin+"/actions/installed")
            return self.page('<p>Create a private GitHub App under your personal account. Choose only the trusted private repositories you want to build. You can enable each one separately in Vuoro. The app can manage runners and add a workflow.</p>'
                f'<form method="post" action="https://github.com/settings/apps/new?state={state}">'
                f'<input type="hidden" name="manifest" value="{html.escape(json.dumps(manifest))}">'
                '<button>Create GitHub App ↗</button></form>')
        if "repo" not in cfg:
            url = "https://github.com/apps/" + urllib.parse.quote(cfg["slug"], safe="") + "/installations/new?state=" + state
            return self.page(f'<p>Select only trusted private repositories, then return to Vuoro.</p><a href="{url}">Install on GitHub ↗</a>')
        repo = html.escape(cfg["repo"])
        if cfg.get("enabled"):
            site = f'<p><a href="https://site.{host}/">Open private static release ↗</a></p>' if cfg.get("publish") else ""
            return self.page(site + f'<p>Configured for {repo}. Each matching job gets a fresh sandbox.</p>'
                f'<a href="https://github.com/{repo}/actions/workflows/vuoro-ci.yml">Check the first run ↗</a>')
        return self.page(f'<p>Add .github/workflows/vuoro-ci.yml to the default branch of <b>{repo}</b>? '
            'Runs on pushes. Tests Node projects with a package lock and checks the sandbox. Existing files are preserved.</p>'
            '<form method="post" action="/actions/enable"><p><label><input type="checkbox" name="publish" value="yes"> Publish public/index.html privately after successful default-branch pushes (static HTML only, 512 KiB maximum).</label></p><button>Enable builds</button></form>')

    def do_GET(self):
        try:
            self.route()
        except Exception:
            self.page('Setup could not finish. Check GitHub permissions, branch rules and the selected private repositories. <a href="/actions/">Retry</a>', 422)

    do_POST = do_GET


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["token"]:
        if CONFIG.exists():
            cfg = json.loads(CONFIG.read_text())
            if cfg.get("enabled"):
                print(json.dumps(dict(repo=cfg["repo"], id=cfg["repo_id"], token=issue(cfg))))
        sys.exit()
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET), Handler) as server:
        SOCKET.chmod(0o660)
        server.serve_forever()
