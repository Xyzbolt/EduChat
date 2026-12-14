"""PySide6 group-chat window for the EduChat desktop client."""

from __future__ import annotations

import html
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..client import EduChatClient, EduChatError
from ..identity import Identity, IdentityStore
from ..paths import tracker_public_key_path
from ..storage import Store

CHANNEL_LABELS = (("vlan", "VLAN"), ("university", "University"))


@dataclass
class AppConfig:
    data_directory: Path
    tracker_address: str | None = None
    tracker_public_key: str | None = None
    port: int = 5001
    tcp_port: int = 5002


class ClientBridge(QObject):
    """Marshals client callbacks from worker threads onto the Qt thread."""

    status = Signal(str, str)
    message = Signal(dict)
    registered = Signal(dict)
    map_updated = Signal(dict)


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.identity_store = IdentityStore(config.data_directory / "identity.json")
        self.store = Store(config.data_directory / "state.json")
        self.client: EduChatClient | None = None
        self.bridge = ClientBridge()
        self._channel = "vlan"
        self._closing = False

        self.setWindowTitle("EduChat")
        self.resize(760, 580)
        self._build_ui()
        self._connect_bridge()

        QTimer.singleShot(0, self._bootstrap)

    # -- construction ----------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        layout = QVBoxLayout(central)

        self.status_label = QLabel("Starting EduChat…")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("Channel"))
        self.channel_box = QComboBox()
        for value, label in CHANNEL_LABELS:
            self.channel_box.addItem(label, value)
        self.channel_box.currentIndexChanged.connect(self._on_channel_changed)
        controls.addWidget(self.channel_box)
        controls.addStretch(1)
        self.refresh_button = QPushButton("Refresh network")
        self.refresh_button.clicked.connect(self._refresh_network)
        controls.addWidget(self.refresh_button)
        layout.addLayout(controls)

        self.transcript = QTextBrowser()
        self.transcript.setOpenExternalLinks(False)
        self.transcript.setPlaceholderText("No messages yet.")
        layout.addWidget(self.transcript, 1)

        composer = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Write a message")
        self.input.returnPressed.connect(self._send)
        composer.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self._send)
        composer.addWidget(self.send_button)
        layout.addLayout(composer)

        self.setCentralWidget(central)
        self._build_menu()

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        refresh = QAction("Refresh network", self)
        refresh.triggered.connect(self._refresh_network)
        file_menu.addAction(refresh)
        copy_id = QAction("Copy my public ID", self)
        copy_id.triggered.connect(self._copy_public_id)
        file_menu.addAction(copy_id)
        file_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

    def _connect_bridge(self) -> None:
        self.bridge.status.connect(self._on_status)
        self.bridge.message.connect(self._on_message)
        self.bridge.registered.connect(self._on_registered)
        self.bridge.map_updated.connect(self._on_map_updated)

    # -- bootstrap -------------------------------------------------------
    def _bootstrap(self) -> None:
        identity = self.identity_store.load()
        if identity is None:
            identity = self._create_identity()
            if identity is None:
                self.close()
                return
        tracker_key = self._resolve_tracker_key()
        if not tracker_key:
            self.close()
            return
        self._start_client(identity, tracker_key)

    def _create_identity(self) -> Identity | None:
        name, accepted = QInputDialog.getText(
            self,
            "Welcome to EduChat",
            "Choose a display name (up to 32 UTF-8 bytes):",
        )
        if not accepted:
            return None
        name = name.strip()
        if not name:
            QMessageBox.warning(self, "Display name required", "Enter a display name to continue.")
            return self._create_identity()
        try:
            return self.identity_store.create(name)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid display name", str(exc))
            return self._create_identity()

    def _resolve_tracker_key(self) -> str | None:
        if self.config.tracker_public_key:
            return self.config.tracker_public_key.strip()
        candidates = [tracker_public_key_path(self.config.data_directory)]
        default_path = tracker_public_key_path()
        if default_path not in candidates:
            candidates.append(default_path)
        for path in candidates:
            if path.exists():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        key, accepted = QInputDialog.getText(
            self,
            "Tracker key",
            "Paste the tracker's base64 public key:",
        )
        if not accepted:
            return None
        key = key.strip()
        if not key:
            return None
        return key

    def _start_client(self, identity: Identity, tracker_key: str) -> None:
        self.client = EduChatClient(
            identity,
            self.identity_store,
            self.store,
            tracker_public_id=tracker_key,
            tracker_address=self.config.tracker_address,
            port=self.config.port,
            tcp_port=self.config.tcp_port,
            on_status=lambda state, detail: self.bridge.status.emit(state, detail),
            on_message=lambda message: self.bridge.message.emit(message),
            on_registered=lambda info: self.bridge.registered.emit(info),
            on_map=lambda info: self.bridge.map_updated.emit(info),
        )
        try:
            self.client.start()
        except EduChatError as exc:
            QMessageBox.critical(self, "EduChat could not start", str(exc))
            self.close()
            return
        self._reload_transcript()

    # -- client callbacks ------------------------------------------------
    def _on_status(self, state: str, detail: str) -> None:
        identity = self.client.public_id[:12] if self.client is not None else ""
        self.status_label.setText(f"{detail}  ·  {state}  ·  {identity}…")

    def _on_registered(self, info: dict[str, Any]) -> None:
        role = info.get("role", "user")
        subnet = info.get("subnet", "?")
        prefix = info.get("prefix", "?")
        self.status_label.setText(f"Online as {role} on {subnet}/{prefix}")

    def _on_message(self, message: dict[str, Any]) -> None:
        if message.get("channel") == self._channel:
            self._reload_transcript()

    def _on_map_updated(self, _info: dict[str, Any]) -> None:
        if self.client is not None:
            self._reload_transcript()

    # -- UI actions ------------------------------------------------------
    def _on_channel_changed(self) -> None:
        channel = self.channel_box.currentData()
        if isinstance(channel, str):
            self._channel = channel
            self._reload_transcript()

    def _reload_transcript(self) -> None:
        messages = [
            message
            for message in self.store.messages(self._channel)
            if message.get("channel") == self._channel
        ]
        self.transcript.clear()
        for message in messages:
            self._append_message(message)
        self.transcript.verticalScrollBar().setValue(
            self.transcript.verticalScrollBar().maximum()
        )

    def _append_message(self, message: dict[str, Any]) -> None:
        sender = html.escape(str(message.get("senderName") or "Unknown"))
        body = html.escape(str(message.get("content") or ""))
        timestamp = message.get("timestampMs")
        stamp = ""
        if isinstance(timestamp, int):
            stamp = time.strftime("%H:%M", time.localtime(timestamp / 1000))
        outgoing = bool(message.get("isOutgoing"))
        prefix = "You" if outgoing else sender
        state = message.get("state")
        suffix = ""
        if outgoing and state in ("sent", "failed", "delivered"):
            suffix = f' <span style="color:#888">[{html.escape(str(state))}]</span>'
        self.transcript.append(
            f'<div style="margin-bottom:6px">'
            f'<span style="color:#888">{stamp}</span> '
            f"<b>{html.escape(prefix)}</b>{suffix}<br>{body}</div>"
        )

    def _send(self) -> None:
        if self.client is None:
            return
        text = self.input.text()
        if not text.strip():
            return
        try:
            self.client.send_group_message(text, self._channel)
        except EduChatError as exc:
            QMessageBox.warning(self, "Message not sent", str(exc))
            return
        self.input.clear()

    def _refresh_network(self) -> None:
        if self.client is not None:
            self.client.refresh_network()

    def _copy_public_id(self) -> None:
        if self.client is None:
            return
        QApplication.clipboard().setText(self.client.public_id)
        self.statusBar().showMessage("Public ID copied", 3000)

    # -- shutdown --------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:
        if self._closing:
            event.accept()
            return
        self._closing = True
        if self.client is not None:
            self.client.stop()
            self.client = None
        super().closeEvent(event)


def run(config: AppConfig) -> int:
    application = QApplication.instance() or QApplication([])
    window = MainWindow(config)
    window.show()
    return application.exec()
