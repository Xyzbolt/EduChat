import socket
import struct
import time

MCAST_GRP = "239.255.1.1"  # Use 239.x.x.x for private/lab multicast
MCAST_PORT = 5007
MULTICAST_TTL = 32  # MUST be > 1 to cross VLAN routers!

# Put the Sender computer's actual University IP here (prevents sending into WSL/Docker/VPN)
SENDER_IP = "0.0.0.0"  # Change to your actual IP (e.g., "10.7.x.x") if you have VMs/WSL installed


def start_sender():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)

    # Set TTL as a packed byte so it survives router hops
    sock.setsockopt(
        socket.IPPROTO_IP,
        socket.IP_MULTICAST_TTL,
        struct.pack("b", MULTICAST_TTL),
    )

    # Force multicast out of the specific network interface
    if SENDER_IP != "0.0.0.0":
        sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_IF,
            socket.inet_aton(SENDER_IP),
        )

    print(
        f"Sending multicast to {MCAST_GRP}:{MCAST_PORT} (TTL={MULTICAST_TTL})..."
    )
    counter = 1
    try:
        while True:
            message = f"Hello Multicast World! (Packet #{counter})"
            sock.sendto(message.encode("utf-8"), (MCAST_GRP, MCAST_PORT))
            print(f"Sent: '{message}'")
            counter += 1
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nSender stopped.")
    finally:
        sock.close()


if __name__ == "__main__":
    start_sender()
