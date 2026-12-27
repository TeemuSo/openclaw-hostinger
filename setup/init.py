"""Initialize named volumes without passing credentials to the gateway or runner."""
import re
import json
import os
from pathlib import Path
import bcrypt

password = os.environ.pop("OWNER_PASSWORD").encode()
if not 16 <= len(password) <= 72:
    raise SystemExit("Choose an owner password between 16 and 72 bytes.")
os.umask(0o077)
hostfile = Path("/settings/host")
domain = os.environ["TRAEFIK_HOST"].lower()
if not re.fullmatch(r"srv[0-9]+\.hstgr\.cloud", domain):
    raise SystemExit("Set TRAEFIK_HOST to your Hostinger VPS hostname.")
host = "panel." + domain
if hostfile.exists() and hostfile.read_text() != host:
    raise SystemExit("Existing installation uses another hostname. Check TRAEFIK_HOST.")
hostfile.write_text(host)
hostfile.chmod(0o644)
for path in ["/state", "/claude", "/broker", "/operator", "/panel"]:
    os.chown(path, 1000, 1000)
    os.chmod(path, 0o755 if path in ("/broker", "/panel") else 0o700)
config = Path("/state/openclaw.json")
if not config.exists():
    config.write_text(json.dumps({"gateway": {
        "mode": "local", "bind": "lan", "trustedProxies": ["172.30.248.2"],
        "auth": {"mode": "trusted-proxy", "trustedProxy": {
            "userHeader": "x-vuoro-user", "allowUsers": ["owner"]}},
        "controlUi": {"allowedOrigins": ["https://chat."+host]}}}))
    os.chown(config, 1000, 1000)
template = Path("/opt/Caddyfile").read_text()
Path("/edge/Caddyfile").write_text(template.replace("PANEL_HOST", host).replace(
    "HASH_VALUE", bcrypt.hashpw(password, bcrypt.gensalt(12)).decode()))
print("Open your panel at https://" + host + "/ and sign in as owner.", flush=True)
