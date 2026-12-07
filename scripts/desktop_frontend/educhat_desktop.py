"""
educhat_desktop.py  -  the EduChat desktop UI
---------------------------------------------
Install:  pip install PySide6 psutil
Run:      python educhat_desktop.py                (username defaults to user-111)
          python educhat_desktop.py user-222       (pick a different username)
          python educhat_desktop.py --demo         (fake network, to test the UI alone)

How the pieces fit together
  * This file is ONLY the user interface. All networking lives in
    educhat_network.py and is reached through exactly three functions:
        network.connect_to_educhat()
        network.send_message(text)
        network.receive_message()   -> {"username", "timestamp", "message_content"}
  * Networking calls can block (wait for the tracker, wait for a packet). If they
    ran on the UI thread the window would freeze, so they run on worker threads:
        ConnectThread   - runs connect_to_educhat() once
        ReceiverThread  - calls receive_message() forever and hands every message
                          to the UI through a Qt signal (the only thread-safe way
                          for a worker thread to touch the interface)
"""

import sys
from datetime import datetime

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget
)

from educhat_network import DemoNetwork, EduChatNetwork


# ----------------------------------------------------------------------------
# Styling (Qt's version of CSS)
# ----------------------------------------------------------------------------
APP_STYLE = """
QMainWindow, QWidget#central { background: #f4f6f8; }
QFrame#topbar { background: #075e54; border: none; }
QLabel#appname { color: white; font-size: 20px; font-weight: 700; }
QLabel#subtitle { color: #d5eee9; font-size: 11px; }
QLabel#status { color: #d5eee9; font-size: 12px; }
QFrame#chatpanel { background: #efeae2; border: 1px solid #e0ddd7; border-radius: 12px; }
QLineEdit {
    background: white; border: 1px solid #d5dbe0; border-radius: 18px;
    padding: 11px 15px; font-size: 14px; color: #202124;
}
QLineEdit:focus { border: 1px solid #128c7e; }
QLineEdit:disabled { background: #eceff1; }
QPushButton {
    background: #128c7e; color: white; border: none; border-radius: 18px;
    padding: 10px 20px; font-weight: 600;
}
QPushButton:hover { background: #0e776b; }
QPushButton:disabled { background: #aab8b5; }
QLabel#hint { color: #667085; font-size: 11px; }
"""


# ----------------------------------------------------------------------------
# Worker threads
# ----------------------------------------------------------------------------
class ConnectThread(QThread):
    """Runs network.connect_to_educhat() in the background (it can take seconds)."""
    succeeded = Signal(dict)   # carries the tracker's reply
    failed = Signal(str)       # carries an error message

    def __init__(self, network):
        super().__init__()
        self.network = network

    def run(self):
        try:
            self.succeeded.emit(self.network.connect_to_educhat())
        except Exception as exc:
            self.failed.emit(str(exc))


class ReceiverThread(QThread):
    """Calls network.receive_message() over and over, forever, until stopped."""
    message_received = Signal(dict)   # {"username", "timestamp", "message_content"}

    def __init__(self, network):
        super().__init__()
        self.network = network
        self._running = True

    def run(self):
        while self._running:
            try:
                message = self.network.receive_message()   # blocks up to ~1s
            except Exception as exc:
                print("receive_message error:", exc)
                self.msleep(200)          # avoid a tight error loop
                continue
            if message:                   # None means "nothing to show"
                self.message_received.emit(message)

    def stop(self):
        self._running = False             # loop exits after the current call returns


# ----------------------------------------------------------------------------
# A single chat bubble
# ----------------------------------------------------------------------------
def format_timestamp(ts):
    """Turn the network's timestamp (unix seconds) into HH:MM for display.
    If your own network code sends a ready-made string, it is shown as-is."""
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%H:%M")
    except (TypeError, ValueError, OSError):
        return str(ts) if ts else datetime.now().strftime("%H:%M")


class MessageBubble(QFrame):
    def __init__(self, sender, message, outgoing, timestamp):
        super().__init__()
        self.setMaximumWidth(620)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        # green bubble for our own messages, white for everyone else's
        self.setStyleSheet("QFrame { background: %s; border-radius: 10px; }"
                           % ("#d9fdd3" if outgoing else "#ffffff"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 7)
        layout.setSpacing(4)

        who = QLabel("You" if outgoing else sender)
        who.setStyleSheet("color: #128c7e; font-size: 11px; font-weight: 700;")
        body = QLabel(message)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("color: #202124; font-size: 14px;")
        when = QLabel(timestamp)
        when.setAlignment(Qt.AlignmentFlag.AlignRight)
        when.setStyleSheet("color: #667085; font-size: 10px;")

        layout.addWidget(who)
        layout.addWidget(body)
        layout.addWidget(when)


# ----------------------------------------------------------------------------
# Main window
# ----------------------------------------------------------------------------
class EduChatWindow(QMainWindow):
    def __init__(self, network):
        super().__init__()
        self.network = network            # EduChatNetwork (or DemoNetwork)
        self.connect_thread = None
        self.receiver_thread = None
        self.connected = False

        self.setWindowTitle("EduChat")
        self.resize(920, 700)

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # --- Header: app name on the left, connection status on the right ---
        header = QFrame()
        header.setObjectName("topbar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 15, 22, 15)
        brand = QVBoxLayout()
        brand.setSpacing(2)
        name = QLabel("EduChat")
        name.setObjectName("appname")
        subtitle = QLabel("Peer-to-peer university messaging prototype")
        subtitle.setObjectName("subtitle")
        brand.addWidget(name)
        brand.addWidget(subtitle)
        header_layout.addLayout(brand)
        header_layout.addStretch()
        self.status_label = QLabel("● Not connected")
        self.status_label.setObjectName("status")
        header_layout.addWidget(self.status_label)
        root.addWidget(header)

        # --- Connection bar: the single "Connect to EduChat" button ---
        bar = QWidget()
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(20, 12, 20, 8)
        self.user_label = QLabel("Signed in as: " + self.network.public_id)
        self.user_label.setObjectName("hint")
        self.connect_button = QPushButton("Connect to EduChat")
        self.connect_button.clicked.connect(self.on_connect_clicked)
        bar_layout.addWidget(self.user_label)
        bar_layout.addStretch()
        bar_layout.addWidget(self.connect_button)
        root.addWidget(bar)

        # --- Chat area: a scrollable column of bubbles ---
        chat_outer = QWidget()
        chat_layout = QVBoxLayout(chat_outer)
        chat_layout.setContentsMargins(20, 4, 20, 8)
        chat_panel = QFrame()
        chat_panel.setObjectName("chatpanel")
        panel_layout = QVBoxLayout(chat_panel)
        panel_layout.setContentsMargins(15, 15, 15, 15)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet("background: transparent;")
        messages_widget = QWidget()
        self.messages_layout = QVBoxLayout(messages_widget)
        self.messages_layout.setContentsMargins(5, 5, 5, 5)
        self.messages_layout.setSpacing(10)
        self.messages_layout.addStretch()   # keeps bubbles pushed to the top
        self.scroll.setWidget(messages_widget)
        panel_layout.addWidget(self.scroll)
        chat_layout.addWidget(chat_panel)
        root.addWidget(chat_outer, 1)

        # --- Composer: text box + Send (disabled until connected) ---
        composer = QWidget()
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(20, 8, 20, 18)
        composer_layout.setSpacing(10)
        self.message_input = QLineEdit()
        self.message_input.setPlaceholderText("Connect to EduChat to start chatting...")
        self.message_input.returnPressed.connect(self.on_send_clicked)   # Enter key
        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.on_send_clicked)
        composer_layout.addWidget(self.message_input, 1)
        composer_layout.addWidget(self.send_button)
        root.addWidget(composer)
        self.set_composer_enabled(False)

        self.add_system_message("Welcome! Click 'Connect to EduChat' to join your campus network.")

    # ------------------------------------------------------------------
    # Showing things on screen
    # ------------------------------------------------------------------
    def add_message(self, sender, message, outgoing, timestamp):
        """Adds one bubble. Our own messages go on the right, others on the left."""
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(4, 0, 4, 0)
        bubble = MessageBubble(sender, message, outgoing, timestamp)
        if outgoing:
            row_layout.addStretch()
            row_layout.addWidget(bubble)
        else:
            row_layout.addWidget(bubble)
            row_layout.addStretch()

        # insert above the trailing stretch so the new bubble lands at the bottom
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, row)
        # scroll down once Qt has finished laying the new bubble out
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def add_system_message(self, text):
        """Status notes ('Connected', errors...) shown as a bubble from 'EduChat'."""
        self.add_message("EduChat", text, False, datetime.now().strftime("%H:%M"))

    def set_composer_enabled(self, enabled):
        self.message_input.setEnabled(enabled)
        self.send_button.setEnabled(enabled)
        if enabled:
            self.message_input.setPlaceholderText("Type a message...")
            self.message_input.setFocus()

    # ------------------------------------------------------------------
    # Connecting
    # ------------------------------------------------------------------
    def on_connect_clicked(self):
        self.connect_button.setEnabled(False)       # prevent double clicks
        self.status_label.setText("● Connecting...")
        self.add_system_message("Connecting to EduChat...")

        # connect_to_educhat() may block for seconds, so run it on its own thread
        self.connect_thread = ConnectThread(self.network)
        self.connect_thread.succeeded.connect(self.on_connect_succeeded)
        self.connect_thread.failed.connect(self.on_connect_failed)
        self.connect_thread.start()

    def on_connect_succeeded(self, info):
        self.connected = True
        role = info.get("role", "user")
        self.status_label.setText("● Connected (%s)" % role)
        self.connect_button.setText("Connected")    # stays disabled
        self.add_system_message("Connected to EduChat as a %s." % role)
        self.set_composer_enabled(True)

        # Start the endless receive loop on its own thread
        self.receiver_thread = ReceiverThread(self.network)
        self.receiver_thread.message_received.connect(self.on_message_received)
        self.receiver_thread.start()

    def on_connect_failed(self, error):
        self.status_label.setText("● Not connected")
        self.connect_button.setEnabled(True)        # let the user try again
        self.add_system_message("Could not connect: " + error)

    # ------------------------------------------------------------------
    # Sending and receiving
    # ------------------------------------------------------------------
    def on_send_clicked(self):
        text = self.message_input.text().strip()
        if not text or not self.connected:
            return
        try:
            # NOTE: we do NOT draw the bubble here. Our own message comes back
            # through receive_message() just like everyone else's, and is drawn
            # in on_message_received().
            self.network.send_message(text)
        except Exception as exc:
            self.add_system_message("Could not send: " + str(exc))
            return
        self.message_input.clear()

    def on_message_received(self, message):
        """Runs on the UI thread for every dict returned by receive_message()."""
        username = message.get("username", "unknown")
        content = message.get("message_content", "")
        when = format_timestamp(message.get("timestamp"))
        outgoing = (username == self.network.public_id)   # is it our own message?
        self.add_message(username, content, outgoing, when)

    # ------------------------------------------------------------------
    # Shutting down cleanly
    # ------------------------------------------------------------------
    def closeEvent(self, event):
        if self.receiver_thread:
            self.receiver_thread.stop()
        self.network.close()                          # unblocks receive_message()
        if self.receiver_thread:
            self.receiver_thread.wait(2000)
        event.accept()


def main():
    args = sys.argv[1:]
    demo = "--demo" in args
    names = [a for a in args if not a.startswith("--")]
    public_id = names[0] if names else "user-111"

    network = DemoNetwork(public_id) if demo else EduChatNetwork(public_id)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(APP_STYLE)
    window = EduChatWindow(network)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
