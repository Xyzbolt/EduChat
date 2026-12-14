"""Desktop entry point for EduChat (terminal UI)."""

from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__
from .constants import TCP_BULK_PORT, UDP_CHAT_PORT
from .paths import data_dir
from .ui.terminal import AppConfig, run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the EduChat terminal client")
    parser.add_argument("--data-dir", default=None, help="application data directory")
    parser.add_argument("--tracker", default=None, help="tracker address as ip:port")
    parser.add_argument("--tracker-key", default=None, help="base64 tracker public key")
    parser.add_argument("--tracker-key-file", default=None, help="file containing the base64 tracker public key")
    parser.add_argument("--port", type=int, default=UDP_CHAT_PORT, help="local UDP port")
    parser.add_argument("--tcp-port", type=int, default=TCP_BULK_PORT, help="local TCP bulk port")
    parser.add_argument("--version", action="version", version=f"EduChat {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    directory = Path(args.data_dir).expanduser() if args.data_dir else data_dir()
    directory.mkdir(parents=True, exist_ok=True)

    tracker_key = args.tracker_key
    if tracker_key is None and args.tracker_key_file:
        tracker_key = Path(args.tracker_key_file).expanduser().read_text(encoding="utf-8").strip()

    config = AppConfig(
        data_directory=directory,
        tracker_address=args.tracker,
        tracker_public_key=tracker_key,
        port=args.port,
        tcp_port=args.tcp_port,
    )
    return asyncio.run(run(config))


if __name__ == "__main__":
    import asyncio
    raise SystemExit(main())
