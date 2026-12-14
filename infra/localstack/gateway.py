"""Forward host loopback traffic to the isolated emulator's fixed API port."""

import asyncio


async def relay(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    while data := await source.read(64 * 1024):
        target.write(data)
        await target.drain()
    target.write_eof()


async def forward(client: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        upstream, peer = await asyncio.open_connection("localstack", 4566)
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(relay(client, peer))
                tasks.create_task(relay(upstream, writer))
        finally:
            peer.close()
    except* OSError:
        # A client can close mid-request or the emulator can be restarting.
        pass
    finally:
        writer.close()


async def main() -> None:
    server = await asyncio.start_server(forward, "0.0.0.0", 4566)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
