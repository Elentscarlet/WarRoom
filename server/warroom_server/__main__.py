import argparse
import asyncio
import os
import sys
from pathlib import Path


def _load_start_ws_server():
    if __package__ in (None, ""):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from server.warroom_server.transport import start_ws_server
    else:
        from .transport import start_ws_server
    return start_ws_server


async def _serve(host: str, port: int) -> None:
    start_ws_server = _load_start_ws_server()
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
    parser.add_argument("--data-dir", default="", help="Override path to Warroom JSON data directory")
    args = parser.parse_args(argv)
    if args.data_dir:
        os.environ["WARROOM_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
    try:
        asyncio.run(_serve(args.host, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
