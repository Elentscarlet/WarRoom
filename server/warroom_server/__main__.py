import argparse
import asyncio
import os
import sys
from pathlib import Path


def _load_server_components():
    if __package__ in (None, ""):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from server.warroom_server import __version__
        from server.warroom_server.transport import start_ws_server
    else:
        from . import __version__
        from .transport import start_ws_server
    return start_ws_server, __version__


async def _serve(host: str, port: int) -> None:
    start_ws_server, version = _load_server_components()
    server = await start_ws_server(host, port)
    sockets = server.sockets or []
    if sockets:
        bound_host, bound_port = sockets[0].getsockname()[:2]
        print(f"Warroom server v{version} listening on ws://{bound_host}:{bound_port}", flush=True)
    async with server:
        await server.serve_forever()


def main(argv: list[str] | None = None) -> None:
    _, version = _load_server_components()
    default_host = os.environ.get("WARROOM_HOST", "127.0.0.1")
    default_port = int(os.environ.get("WARROOM_PORT") or os.environ.get("PORT") or "8765")
    parser = argparse.ArgumentParser(description="Warroom WebSocket game server")
    parser.add_argument("--version", action="version", version=f"Warroom server v{version}")
    parser.add_argument("--host", default=default_host)
    parser.add_argument("--port", type=int, default=default_port)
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
