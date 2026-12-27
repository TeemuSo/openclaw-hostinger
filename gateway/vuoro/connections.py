"""Owner-only setup. Keep credentials inside the gateway, outside the workspace."""
from pathlib import Path
import http.client
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time

ROOT = Path.home() / ".openclaw"
CONFIG = ROOT / "openclaw.json"
TOKEN = ROOT / "vuoro-telegram.token"
BOT = ROOT / "vuoro-telegram.name"


def write(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        tmp.write(value)
    os.replace(tmp.name, path)


def enroll_owner():
    config = json.loads(CONFIG.read_text())
    gateway = config.get("gateway", {})
    auth = gateway.get("auth", {})
    proxy = auth.get("trustedProxy", {})
    if (auth.get("mode") == "trusted-proxy" and gateway.get("trustedProxies") == ["172.30.248.2"]
            and proxy.get("userHeader") == "x-vuoro-user" and proxy.get("allowUsers") == ["owner"]
            and "deviceAutoApprove" not in proxy):
        proxy["deviceAutoApprove"] = {"enabled": True, "scopes": ["operator.read", "operator.write"]}
        write(CONFIG, json.dumps(config, indent=2) + "\n")


def telegram(token, method):
    # Fixed HTTPS destination, no redirects, no URL or error body in logs.
    client = http.client.HTTPSConnection("api.telegram.org", timeout=8)
    try:
        client.request("POST", "/bot" + token + "/" + method, body=b"")
        response = client.getresponse()
        if response.status == 401 or response.status == 404:
            raise ValueError()
        if response.status != 200:
            raise OSError()
        return json.loads(response.read(4_000_000))["result"]
    finally:
        client.close()


class Telegram:
    def __init__(self, offline):
        self.offline = offline
        self.lock = threading.Lock()
        self.pending = None

    def expire(self, nonce):
        with self.lock:
            if self.pending and self.pending[1] == nonce:
                self.pending = None

    def request(self, args):
        if len(args) != 4 or not all(isinstance(a, str) for a in args):
            return None
        _, action, key, token = args
        if not re.fullmatch("[a-f0-9]{32}", key):
            return None
        try:
            with self.lock:
                return self.handle(action, key, token)
        except (OSError, http.client.HTTPException, subprocess.SubprocessError):
            return {"phase": "unavailable"}
        except (ValueError, KeyError, TypeError, AttributeError):
            return {"phase": "invalid"}

    def handle(self, action, key, token):
        current = json.loads(CONFIG.read_text()).get("channels", {}).get("telegram")
        if current:
            if current.get("enabled") and current.get("tokenFile") == str(TOKEN) and BOT.exists() and TOKEN.exists():
                return {"phase": "configured", "bot": BOT.read_text().strip()}
            return {"phase": "existing"}
        if action == "status":
            return {"phase": "idle"}
        if action == "start":
            if not re.fullmatch(r"[0-9]{5,16}:[A-Za-z0-9_-]{30,100}", token):
                return {"phase": "invalid"}
            bot = telegram(token, "getMe")
            if not bot.get("is_bot") or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", bot["username"]):
                return {"phase": "invalid"}
            if telegram(token, "getWebhookInfo").get("url"):
                return {"phase": "webhook"}
            nonce = secrets.token_urlsafe(24)
            self.pending = key, nonce, token, bot["username"], time.monotonic()+600
            timer = threading.Timer(600, self.expire, args=(nonce,))
            timer.daemon = True
            timer.start()
            return {"phase": "verify", "bot": bot["username"], "nonce": nonce}
        if not self.pending or key != self.pending[0] or time.monotonic() >= self.pending[-1]:
            return {"phase": "expired"}
        if action == "cancel":
            self.pending = None
            return {"phase": "idle"}
        if action != "finish" or token:
            return None
        _, nonce, token, name, _ = self.pending
        for update in telegram(token, "getUpdates"):
            msg = update.get("message", {})
            sender = msg.get("from", {})
            uid = sender.get("id")
            if (msg.get("text") == "/start " + nonce and msg.get("chat", {}).get("type") == "private"
                    and type(uid) is int and uid > 0 and msg["chat"]["id"] == uid and sender.get("is_bot") is False):
                break
        else:
            return {"phase": "waiting"}
        with self.offline():
            config = json.loads(CONFIG.read_text())
            channels = config.setdefault("channels", {})
            if channels.get("telegram"):
                return {"phase": "existing"}
            channels["telegram"] = {"enabled": True, "tokenFile": str(TOKEN), "dmPolicy": "allowlist",
                                    "allowFrom": [str(uid)], "groupPolicy": "disabled"}
            write(TOKEN, token)
            write(BOT, name)
            write(CONFIG, json.dumps(config, indent=2) + "\n")
        self.pending = None
        return {"phase": "configured", "bot": name}
