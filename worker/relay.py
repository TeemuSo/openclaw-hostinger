"""Map the worker's loopback proxy port to its only outbound Unix socket."""
import asyncio
from egress import copy


async def forward(reader, writer):
    remote, sock = await asyncio.open_unix_connection("/out/proxy")
    try:
        tasks = {asyncio.create_task(copy(reader, sock)), asyncio.create_task(copy(remote, writer))}
        _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        sock.close()
        writer.close()


async def main():
    async with await asyncio.start_server(forward, "127.0.0.1", 3128) as server:
        await server.serve_forever()


asyncio.run(main())
