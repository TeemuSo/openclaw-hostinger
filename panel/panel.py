import os
from pathlib import Path
import socket
import server

server.HOST = Path("/settings/host").read_text()
path = Path("/panel/http.sock")
path.unlink(missing_ok=True)
with socket.socket(socket.AF_UNIX) as listener:
    listener.bind(str(path))
    path.chmod(0o666)
    listener.listen(8)
    with server.OperatorServer(listener, Path.home() / "transfers.json") as http:
        http.serve_forever()
