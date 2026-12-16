"""Sidecar process launcher binding 127.0.0.1:0 and signaling readiness to Electron Main."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys

import uvicorn

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.main import create_app


def _bind_loopback_socket(port: int) -> tuple[socket.socket, int]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(128)
    actual_port = int(sock.getsockname()[1])
    return sock, actual_port


def _resolve_requested_port(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Saarthi FastAPI sidecar runner")
    parser.add_argument("--port", type=int, default=None, help="Loopback port (0 for ephemeral)")
    args, _ = parser.parse_known_args(argv)
    if args.port is not None:
        return args.port if 0 <= args.port <= 65535 else 0

    raw_port = os.environ.get("SAARTHI_BACKEND_PORT")
    if raw_port is None:
        return 0
    try:
        parsed = int(raw_port)
    except ValueError:
        return 0
    return parsed if 0 <= parsed <= 65535 else 0


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)

    requested_port = _resolve_requested_port()

    sock, actual_port = _bind_loopback_socket(requested_port)
    application = create_app(settings=settings)

    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=actual_port,
        log_level=settings.log_level,
        access_log=False,
        log_config=None,
    )
    server = uvicorn.Server(config)

    def _trigger_graceful_exit() -> None:
        server.should_exit = True

    application.state.shutdown_handler = _trigger_graceful_exit

    # Emit single-line readiness handshake expected by Electron Main (DOC-07)
    sys.stdout.write(json.dumps({"status": "ready", "port": actual_port}) + "\n")
    sys.stdout.flush()

    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
