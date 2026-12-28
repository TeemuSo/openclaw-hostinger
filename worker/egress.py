"""HTTPS CONNECT only. Resolve once and connect to a validated public IP."""
import asyncio
import ipaddress
import re
from pathlib import Path
import socket

HOSTS = ("github.com", "githubusercontent.com", "githubassets.com", "actions.githubusercontent.com",
         "blob.core.windows.net")
POLICY = Path("/policy/checks")
PACKAGES = {"node": ("npmjs.org", "npmjs.com", "nodejs.org", "yarnpkg.com"),
            "python": ("pypi.org", "files.pythonhosted.org")}


def target(line):
    match = re.fullmatch(rb"CONNECT ([a-zA-Z0-9.-]{1,253}):443 HTTP/1\.[01]", line)
    if not match:
        raise ValueError()
    name = match[1].decode().lower()
    try:
        profiles = POLICY.read_text().split()
    except OSError:
        profiles = []
    packages = [domain for p in profiles for domain in PACKAGES.get(p, ())]
    if not any(name == h or name.endswith("."+h) for h in (*HOSTS, *packages)):
        raise ValueError()
    return name


async def copy(reader, writer):
    while data := await asyncio.wait_for(reader.read(65536), 180):
        writer.write(data)
        await writer.drain()


async def tunnel(reader, writer):
    upstream = None
    try:
        request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        name = target(request.split(b"\r\n", 1)[0])
        answers = await asyncio.get_running_loop().getaddrinfo(name, 443, family=socket.AF_INET,
                                                              type=socket.SOCK_STREAM)
        ip = ipaddress.ip_address(answers[0][4][0])
        if not ip.is_global or ip.is_multicast:
            raise ValueError()
        remote, upstream = await asyncio.wait_for(asyncio.open_connection(str(ip), 443), 15)
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()
        tasks = {asyncio.create_task(copy(reader, upstream)), asyncio.create_task(copy(remote, writer))}
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    except Exception:
        if upstream is None:
            writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
    finally:
        if upstream:
            upstream.close()
        writer.close()


async def main():
    path = Path("/out/proxy")
    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(tunnel, str(path), limit=8192)
    path.chmod(0o666)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
