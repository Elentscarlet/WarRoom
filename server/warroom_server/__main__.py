import argparse
import asyncio
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from server.warroom_server.transport import start_ws_server
else:
    from .transport import start_ws_server


async def _serve(host: str, port: int) -> None:
    server = await start_ws_server(host, port)
    sockets = server.sockets or []
    if sockets:
        bound_host, bound_port = sockets[0].getsockname()[:2]
        print(f"Warroom server listening on ws://{bound_host}:{bound_port}", flush=True)
    async with server:
        await server.serve_forever()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Warroom WebSocket game server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    try:
        asyncio.run(_serve(args.host, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
