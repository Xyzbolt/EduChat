"""Minimal terminal UI for EduChat - clean asyncio-based design."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

from ..client import EduChatClient, EduChatError
from ..identity import Identity, IdentityStore
from ..paths import tracker_public_key_path
from ..storage import Store


@dataclass
class AppConfig:
    data_directory: Path
    tracker_address: Optional[str] = None
    tracker_public_key: Optional[str] = None
    port: int = 5001
    tcp_port: int = 5002


class TerminalUI:
    """Clean terminal interface with async input."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.console = Console(
            theme=Theme({"dim": "color(8)", "info": "cyan", "warn": "yellow", "error": "red"})
        )
        self.identity_store = IdentityStore(config.data_directory / "identity.json")
        self.store = Store(config.data_directory / "state.json")
        self.client: Optional[EduChatClient] = None
        self._running = False

        self.channel = "vlan"
        self.messages: list[tuple[dict[str, Any], bool]] = []
        self.status_text = "Starting…"
        self.identity_short = ""

    def _print_header(self) -> None:
        self.console.clear()
        self.console.rule(f"[bold]EduChat[/bold]  •  {self.status_text}  •  {self.identity_short}")

    def _print_messages(self, count: int = 20) -> None:
        recent = self.messages[-count:] if self.messages else []
        for msg, outgoing in recent:
            if msg.get("channel") != self.channel:
                continue
            sender = msg.get("senderName", "Unknown")
            body = msg.get("content", "")
            ts = msg.get("timestampMs")
            stamp = time.strftime("%H:%M", time.localtime(ts / 1000)) if isinstance(ts, int) else ""

            text = Text()
            if stamp:
                text.append(f"{stamp} ", style="dim")

            if outgoing:
                text.append("▸ ", style="bold green")
                text.append(body, style="white")
                state = msg.get("state", "")
                if state:
                    text.append(f" [{state}]", style="dim green")
            else:
                text.append(f"{sender}: ", style="bold cyan")
                text.append(body, style="white")

            self.console.print(text)

    def _print_prompt(self) -> None:
        ch_style = "green" if self.channel == "vlan" else "yellow"
        self.console.print(f"[bold {ch_style}][{self.channel}][/bold {ch_style}] ", end="")

    async def _async_input(self, prompt: str = "") -> str:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: input(prompt))

    async def _prompt_identity(self) -> Optional[Identity]:
        self.console.print(Panel(
            "[bold]Welcome to EduChat[/bold]\nEnter your display name (max 32 chars):",
            border_style="blue"
        ))
        while True:
            name = (await self._async_input("Display name: ")).strip()
            if name:
                try:
                    return self.identity_store.create(name)
                except ValueError as e:
                    self.console.print(f"[error]{e}[/error]")

    def _resolve_tracker_key(self) -> Optional[str]:
        if self.config.tracker_public_key:
            return self.config.tracker_public_key.strip()
        for path in [tracker_public_key_path(self.config.data_directory), tracker_public_key_path()]:
            if path.exists():
                return path.read_text(encoding="utf-8").strip()
        return None

    def _on_status(self, state: str, detail: str) -> None:
        self.status_text = f"{state}: {detail}"
        self.identity_short = self.client.public_id[:12] + "…" if self.client else ""
        self._print_header()

    def _on_message(self, message: dict[str, Any]) -> None:
        if message.get("channel") == self.channel:
            self.messages.append((message, message.get("isOutgoing", False)))
        self._print_header()
        self._print_messages()

    def _on_registered(self, info: dict[str, Any]) -> None:
        role = info.get("role", "user")
        subnet = info.get("subnet", "?")
        prefix = info.get("prefix", "?")
        self._on_status("online", f"Online as {role} on {subnet}/{prefix}")

    async def run(self) -> int:
        identity = self.identity_store.load()
        if identity is None:
            identity = await self._prompt_identity()
            if identity is None:
                return 1

        tracker_key = self._resolve_tracker_key()
        if not tracker_key:
            self.console.print("[error]Tracker public key required. Use --tracker-key-file or --tracker-key[/error]")
            return 1

        self.client = EduChatClient(
            identity,
            self.identity_store,
            self.store,
            tracker_public_id=tracker_key,
            tracker_address=self.config.tracker_address,
            port=self.config.port,
            tcp_port=self.config.tcp_port,
            on_status=self._on_status,
            on_message=self._on_message,
            on_registered=self._on_registered,
        )

        self._running = True
        self.client.start()

        # Load history
        for msg in self.store.messages(self.channel):
            self.messages.append((msg, msg.get("isOutgoing", False)))

        self._print_header()
        self._print_messages()

        self.console.print("[dim]Type /help for commands. Ctrl+C to quit.[/dim]")

        try:
            while self._running:
                self._print_prompt()
                try:
                    line = await self._async_input("")
                    await self._handle_command(line.strip())
                except (EOFError, KeyboardInterrupt):
                    break
        finally:
            self._running = False
            if self.client:
                self.client.stop()
            self.console.print("\n[info]Goodbye![/info]")

        return 0

    async def _handle_command(self, line: str) -> None:
        if not line:
            return

        if line.startswith("/"):
            await self._handle_slash(line)
        else:
            await self._send(line)

    async def _handle_slash(self, line: str) -> None:
        parts = line.split()
        cmd = parts[0].lower()

        if cmd in ("/quit", "/q", "/exit"):
            self._running = False
        elif cmd in ("/channel", "/c", "/ch"):
            if len(parts) > 1 and parts[1] in ("vlan", "university", "v", "u"):
                ch = "vlan" if parts[1] in ("v", "vlan") else "university"
                self.channel = ch
                self._load_channel_history()
                self._print_header()
                self._print_messages()
        elif cmd in ("/help", "/h", "/?"):
            self._show_help()
        elif cmd == "/refresh":
            if self.client:
                self.client.refresh_network()
        elif cmd == "/id":
            if self.client:
                self.console.print(f"\n[info]Your public ID:[/info] {self.client.public_id}\n")
        elif cmd == "/history":
            self._print_messages(50)
        else:
            self.console.print(f"[warn]Unknown command: {cmd}. Type /help[/warn]")

    async def _send(self, text: str) -> None:
        if not self.client:
            return
        try:
            self.client.send_group_message(text, self.channel)
        except EduChatError as e:
            self._on_status("offline", f"Send failed: {e}")

    def _load_channel_history(self) -> None:
        self.messages = [
            (msg, msg.get("isOutgoing", False))
            for msg in self.store.messages(self.channel)
        ]

    def _show_help(self) -> None:
        self.console.print(Panel(
            "[bold]Commands:[/bold]\n"
            "  /channel vlan|u    Switch channel (v/u)\n"
            "  /refresh           Re-discover network\n"
            "  /id                Show your public ID\n"
            "  /history           Show more history\n"
            "  /help              This help\n"
            "  /quit              Exit",
            title="Help",
            border_style="blue"
        ))


async def run(config: AppConfig) -> int:
    ui = TerminalUI(config)
    return await ui.run()
