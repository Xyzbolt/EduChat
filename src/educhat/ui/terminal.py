"""Minimal terminal UI for EduChat - clean REPL."""

from __future__ import annotations

import asyncio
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
from ..storage import Store, dm_conversation_id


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
        self.dm_peer: Optional[str] = None
        self._seen_ids: set[str] = set()

    def _active_conversation(self) -> str:
        if self.dm_peer:
            return dm_conversation_id(self.dm_peer)
        return self.channel

    def _prompt_label(self) -> str:
        if self.dm_peer:
            short = self.dm_peer[:12] + "…"
            return f"[dm:{short}]> "
        return f"[{self.channel}]> "

    def _print_message(self, message: dict[str, Any], outgoing: bool) -> None:
        msg_id = message.get("id")
        if isinstance(msg_id, str):
            if msg_id in self._seen_ids:
                return
            self._seen_ids.add(msg_id)
        sender = message.get("senderName", "Unknown")
        body = message.get("content", "")
        ts = message.get("timestampMs")
        stamp = time.strftime("%H:%M", time.localtime(ts / 1000)) if isinstance(ts, int) else ""

        line = Text()
        if stamp:
            line.append(f"{stamp} ", style="dim")
        if outgoing:
            line.append("you", style="bold green")
            state = message.get("state", "")
            if state:
                line.append(f" [{state}]", style="dim green")
            line.append(": ", style="bold green")
            line.append(body)
        else:
            line.append(sender, style="bold cyan")
            line.append(": ")
            line.append(body)
        self.console.print(line)

    async def _async_input(self, prompt: str) -> str:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: input(prompt))

    async def _prompt_identity(self) -> Optional[Identity]:
        self.console.print(Panel(
            "[bold]Welcome to EduChat[/bold]\nEnter your display name (max 32 UTF-8 chars).",
            border_style="blue",
        ))
        while True:
            try:
                name = (await self._async_input("Display name: ")).strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if not name:
                continue
            try:
                return self.identity_store.create(name)
            except ValueError as exc:
                self.console.print(f"[error]{exc}[/error]")

    def _resolve_tracker_key(self) -> Optional[str]:
        if self.config.tracker_public_key:
            return self.config.tracker_public_key.strip()
        for path in [tracker_public_key_path(self.config.data_directory), tracker_public_key_path()]:
            if path.exists():
                value = path.read_text(encoding="utf-8").strip()
                if value:
                    return value
        return None

    def _on_status(self, state: str, detail: str) -> None:
        style = {"online": "green", "offline": "red", "starting": "yellow", "discovering": "yellow"}.get(state, "dim")
        ident = self.client.public_id[:12] + "…" if self.client else ""
        suffix = f" ({ident})" if ident else ""
        self.console.print(f"[{style}]●[/{style}] {detail}{suffix}")

    def _on_message(self, message: dict[str, Any]) -> None:
        if message.get("conversationId") == self._active_conversation():
            self._print_message(message, bool(message.get("isOutgoing")))

    def _on_registered(self, info: dict[str, Any]) -> None:
        role = info.get("role", "user")
        subnet = info.get("subnet", "?")
        prefix = info.get("prefix", "?")
        self.console.print(f"[green]●[/green] Registered as {role} on {subnet}/{prefix}")

    def _load_history(self) -> None:
        self._seen_ids.clear()
        for message in self.store.messages(self._active_conversation()):
            self._print_message(message, bool(message.get("isOutgoing")))

    def _show_help(self) -> None:
        self.console.print(Panel(
            "[bold]Commands[/bold]\n"
            "  /c vlan|u          switch group channel\n"
            "  /dm <public_id>    open DM with peer (online only)\n"
            "  /dmoff             leave DM mode\n"
            "  /file <path>       send file in active DM (online only)\n"
            "  /refresh           re-discover network / resync\n"
            "  /id                show your public ID\n"
            "  /history           reload current conversation\n"
            "  /help              show this help\n"
            "  /quit              exit",
            border_style="blue",
        ))

    async def run(self) -> int:
        identity = self.identity_store.load()
        if identity is None:
            identity = await self._prompt_identity()
            if identity is None:
                return 1

        tracker_key = self._resolve_tracker_key()
        if not tracker_key:
            self.console.print("[error]Tracker public key required. Use --tracker-key-file or --tracker-key.[/error]")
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

        self.console.print(Panel(
            f"[bold]EduChat[/bold]  minimal terminal client\n"
            f"data: {self.config.data_directory}\n"
            f"channel: {self.channel}  (use /c u for university, /dm <id> for DM)",
            border_style="blue",
        ))

        self._running = True
        try:
            self.client.start()
        except EduChatError as exc:
            self.console.print(f"[error]{exc}[/error]")
            return 1

        self._load_history()
        self.console.print("[dim]Type a message, or /help. Ctrl+C to quit.[/dim]")

        try:
            while self._running:
                try:
                    line = await self._async_input(self._prompt_label())
                except (EOFError, KeyboardInterrupt):
                    break
                await self._handle_command(line.strip())
        finally:
            self._running = False
            if self.client:
                self.client.stop()
            self.console.print("[dim]Goodbye.[/dim]")
        return 0

    async def _handle_command(self, line: str) -> None:
        if not line:
            return
        if line.startswith("/"):
            await self._handle_slash(line)
            return
        if not self.client:
            return
        try:
            if self.dm_peer:
                self.client.send_dm_message(self.dm_peer, line)
            else:
                self.client.send_group_message(line, self.channel)
        except EduChatError as exc:
            self.console.print(f"[error]send failed: {exc}[/error]")

    async def _handle_slash(self, line: str) -> None:
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd in ("/quit", "/q", "/exit"):
            self._running = False
            return
        if cmd in ("/channel", "/c", "/ch"):
            if arg not in ("vlan", "university", "v", "u"):
                self.console.print("[warn]usage: /c vlan|u[/warn]")
                return
            self.channel = "vlan" if arg in ("v", "vlan") else "university"
            self.dm_peer = None
            self.console.print(f"[info]channel: {self.channel}[/info]")
            self._load_history()
            return
        if cmd == "/dm":
            if not arg:
                self.console.print("[warn]usage: /dm <peer_public_id>[/warn]")
                return
            self.dm_peer = arg
            self.console.print(f"[info]dm mode: {self.dm_peer[:12]}… (online only)[/info]")
            self._load_history()
            return
        if cmd == "/dmoff":
            self.dm_peer = None
            self.console.print(f"[info]back to channel: {self.channel}[/info]")
            self._load_history()
            return
        if cmd == "/file":
            if not self.dm_peer or not self.client:
                self.console.print("[warn]open a DM first: /dm <peer_public_id>[/warn]")
                return
            if not arg:
                self.console.print("[warn]usage: /file <path>[/warn]")
                return
            try:
                offer = self.client.send_file_offer(self.dm_peer, arg)
                self.console.print(f"[info]file offer sent: {offer['name']} ({offer['size']} bytes)[/info]")
            except Exception as exc:
                self.console.print(f"[error]file failed: {exc}[/error]")
            return
        if cmd in ("/help", "/h", "/?"):
            self._show_help()
            return
        if cmd == "/refresh":
            if self.client:
                self.client.refresh_network()
                self.console.print("[info]refresh requested[/info]")
            return
        if cmd == "/id":
            if self.client:
                self.console.print(f"[info]public_id:[/info] {self.client.public_id}")
            return
        if cmd == "/history":
            self._load_history()
            return
        self.console.print(f"[warn]unknown command: {cmd} (try /help)[/warn]")


async def run(config: AppConfig) -> int:
    ui = TerminalUI(config)
    return await ui.run()
