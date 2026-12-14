"""UDP broadcast, interface discovery, and TCP bulk framing."""

from __future__ import annotations

import ipaddress
import socket
import struct
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psutil

from .canonical import CanonicalJSONError, dump_bytes, loads_object
from .constants import (
    MAX_UDP_DATAGRAM,
    TCP_BULK_PORT,
    TCP_HEADER_MAX,
    TCP_IDLE_TIMEOUT_MS,
    UDP_CHAT_PORT,
)

Address = tuple[str, int]


class NetworkError(RuntimeError):
    """Raised when the local network cannot satisfy the protocol."""


@dataclass(frozen=True)
class NetworkInfo:
    local_ip: str
    subnet: str
    prefix: int
    broadcast: str

    @property
    def network(self) -> ipaddress.IPv4Network:
        return ipaddress.IPv4Network(f"{self.subnet}/{self.prefix}")

    def contains(self, address: str) -> bool:
        try:
            return ipaddress.IPv4Address(address) in self.network
        except ipaddress.AddressValueError:
            return False


def _local_ip_for_default_route() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
    except OSError:
        return None
    if address.startswith("127.") or address == "0.0.0.0":
        return None
    return address


def discover_network(interface: str | None = None) -> NetworkInfo:
    """Find the active IPv4 interface and derive its subnet and broadcast."""
    route_ip = _local_ip_for_default_route()
    stats = psutil.net_if_stats()
    candidates: list[tuple[str, NetworkInfo]] = []

    for name, addresses in psutil.net_if_addrs().items():
        if interface is not None and name != interface:
            continue
        interface_stats = stats.get(name)
        if interface_stats is not None and not interface_stats.isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET:
                continue
            if not address.address or not address.netmask:
                continue
            try:
                interface_network = ipaddress.IPv4Interface(
                    f"{address.address}/{address.netmask}"
                )
            except ValueError:
                continue
            network = interface_network.network
            if network.prefixlen < 8 or network.prefixlen > 30:
                continue
            info = NetworkInfo(
                local_ip=str(interface_network.ip),
                subnet=str(network.network_address),
                prefix=network.prefixlen,
                broadcast=str(network.broadcast_address),
            )
            candidates.append((name, info))

    if not candidates:
        raise NetworkError("no usable IPv4 interface found")

    if route_ip is not None:
        for _name, info in candidates:
            if info.local_ip == route_ip:
                return info
    return candidates[0][1]


class UdpEndpoint:
    """One UDP socket with a background receive loop."""

    def __init__(
        self,
        port: int,
        *,
        bind: str = "0.0.0.0",
        broadcast: bool = True,
        timeout: float = 0.5,
        reuse_address: bool = True,
    ) -> None:
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if reuse_address:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if broadcast:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.socket.bind((bind, port))
        self.socket.settimeout(timeout)
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None
        self._handler: Callable[[bytes, Address], None] | None = None

    @property
    def port(self) -> int:
        return int(self.socket.getsockname()[1])

    def start(self, handler: Callable[[bytes, Address], None]) -> None:
        if self._thread is not None:
            raise RuntimeError("endpoint is already running")
        self._handler = handler
        self._thread = threading.Thread(target=self._receive_loop, name="educhat-udp", daemon=True)
        self._thread.start()

    def _receive_loop(self) -> None:
        while not self._closed.is_set():
            try:
                data, address = self.socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            if self._handler is not None:
                try:
                    self._handler(data, address)
                except Exception:
                    # A malformed datagram must never stop the receive loop.
                    continue

    def send_bytes(self, data: bytes, address: Address) -> None:
        if self._closed.is_set():
            raise NetworkError("socket is closed")
        self.socket.sendto(data, address)

    def send(self, packet: dict[str, Any], address: Address, limit: int = MAX_UDP_DATAGRAM) -> None:
        encoded = dump_bytes(packet)
        if len(encoded) > limit:
            raise CanonicalJSONError(
                f"datagram is {len(encoded)} bytes; the limit is {limit}"
            )
        self.send_bytes(encoded, address)

    def broadcast_bytes(self, data: bytes, broadcast_ip: str, port: int) -> None:
        self.send_bytes(data, (broadcast_ip, port))

    def broadcast(
        self,
        packet: dict[str, Any],
        broadcast_ip: str,
        port: int,
        limit: int = MAX_UDP_DATAGRAM,
    ) -> None:
        self.send(packet, (broadcast_ip, port), limit=limit)

    def close(self) -> None:
        self._closed.set()
        try:
            self.socket.close()
        except OSError:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)


def send_frame(
    sock: socket.socket,
    header: dict[str, Any],
    payload: bytes = b"",
    max_header: int = TCP_HEADER_MAX,
) -> None:
    header_bytes = dump_bytes(header)
    if len(header_bytes) > max_header:
        raise CanonicalJSONError(f"TCP header exceeds {max_header} bytes")
    sock.sendall(struct.pack("!I", len(header_bytes)) + header_bytes + payload)


def recv_exact(sock: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        block = sock.recv(count - len(chunks))
        if not block:
            raise NetworkError("connection closed while reading a frame")
        chunks.extend(block)
    return bytes(chunks)


def recv_frame_header(sock: socket.socket, max_header: int = TCP_HEADER_MAX) -> dict[str, Any]:
    length = struct.unpack("!I", recv_exact(sock, 4))[0]
    if length > max_header:
        raise NetworkError(f"TCP header is {length} bytes; the limit is {max_header}")
    return loads_object(recv_exact(sock, length))


class TcpServer:
    """Accept one-frame connections and run a handler per connection."""

    def __init__(
        self,
        handler: Callable[[socket.socket, Address], None],
        *,
        port: int = TCP_BULK_PORT,
        bind: str = "0.0.0.0",
    ) -> None:
        self.handler = handler
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind((bind, port))
        self.socket.listen(16)
        self.socket.settimeout(0.5)
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.socket.getsockname()[1])

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("server is already running")
        self._thread = threading.Thread(target=self._accept_loop, name="educhat-tcp", daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        while not self._closed.is_set():
            try:
                connection, address = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            connection.settimeout(TCP_IDLE_TIMEOUT_MS / 1000)
            threading.Thread(
                target=self._run_handler,
                args=(connection, address),
                name="educhat-tcp-conn",
                daemon=True,
            ).start()

    def _run_handler(self, connection: socket.socket, address: Address) -> None:
        try:
            self.handler(connection, address)
        except Exception:
            pass
        finally:
            try:
                connection.close()
            except OSError:
                pass

    def close(self) -> None:
        self._closed.set()
        try:
            self.socket.close()
        except OSError:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)


def tcp_request(
    address: Address,
    header: dict[str, Any],
    *,
    timeout: float = TCP_IDLE_TIMEOUT_MS / 1000,
    max_header: int = TCP_HEADER_MAX,
) -> dict[str, Any]:
    with socket.create_connection(address, timeout=timeout) as connection:
        connection.settimeout(timeout)
        send_frame(connection, header)
        return recv_frame_header(connection, max_header=max_header)


def chat_address(tracker_address: str) -> Address:
    """Turn an ``ip:port`` peer address into a TCP bulk address."""
    host, _port = split_address(tracker_address)
    return (host, TCP_BULK_PORT)


def split_address(value: str) -> Address:
    try:
        host, port_text = value.rsplit(":", 1)
        port = int(port_text)
    except (ValueError, AttributeError) as exc:
        raise NetworkError(f"invalid address: {value!r}") from exc
    if not host or not 0 < port < 65536:
        raise NetworkError(f"invalid address: {value!r}")
    return host, port


def format_address(address: Address) -> str:
    return f"{address[0]}:{address[1]}"


def default_port() -> int:
    return UDP_CHAT_PORT
