"""Hostinger owner API. Reuse the panel's proxy, origin and request-header checks."""
import json
from pathlib import Path
import socket
import server
import adapter
import automation
from github_device import AuthError
from urllib.parse import parse_qs, urlsplit


class Owner(server.Handler):
    def api(self):
        if self.command == "GET" and self.path == "/api/status":
            return self.send(200, dict(adapter.status(), model=adapter.probe(["model"]),
                                       openclawUrl="https://chat." + server.HOST))
        if self.command=="GET" and self.path.split("?",1)[0]=="/api/automation":
            query=parse_qs(urlsplit(self.path).query)
            if len(query.get("repo",[]))!=1:
                return self.send(400,{"error":"Choose a repository."})
            return self.send(200,automation.status(query["repo"][0]))
        if self.command=="POST" and self.path=="/api/automation":
            size=self.headers.get_all("Content-Length",[])
            if (self.headers.get_content_type()!="application/json" or "Transfer-Encoding" in self.headers
                or len(size)!=1 or not size[0].isdigit() or not 0<int(size[0])<=4096):
                return self.send(400,{"error":"Invalid onboarding request."})
            try:
                return self.send(200,automation.change(json.loads(self.rfile.read(int(size[0])))))
            except (ValueError,TypeError,KeyError):
                return self.send(400,{"error":"Invalid onboarding request."})
        if self.command != "POST" or self.path not in ("/api/account", "/api/telegram"):
            return super().api()
        size = self.headers.get_all("Content-Length", [])
        if (self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers
                or len(size) != 1 or not size[0].isdigit() or len(size[0]) > 4 or int(size[0]) > 900):
            return self.send(400, {"error": "Invalid sign-in request."})
        try:
            body = json.loads(self.rfile.read(int(size[0])))
            fields = ("action", "key", "token") if self.path == "/api/telegram" else ("provider", "action", "key", "code")
            args = [body[k] for k in fields]
            if not all(isinstance(x, str) for x in args):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            return self.send(400, {"error": "Invalid sign-in request."})
        response = adapter.probe([self.path.split("/")[-1], *args])
        if not isinstance(response, dict):
            return self.send(503, {"error": "Sign-in unavailable. Try again."})
        return self.send(200, response)


server.HOST = Path("/settings/host").read_text()
server.Handler = Owner
path = Path("/panel/http.sock")
path.unlink(missing_ok=True)
with socket.socket(socket.AF_UNIX) as listener:
    listener.bind(str(path))
    path.chmod(0o666)
    listener.listen(8)
    with server.OperatorServer(listener, Path.home() / "transfers.json") as http:
        http.serve_forever()
