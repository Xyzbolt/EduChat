import socket
import struct

MCAST_GRP = "239.255.1.1"
MCAST_PORT = 5007
BUFFER_SIZE = 1024

# IMPORTANT: Put the Receiver's actual University IP here (e.g., "10.7.76.139")
# This ensures the IGMP Join request actually goes out to the University router!
RECEIVER_IP = "10.7.76.139"


def start_receiver():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    # Bind to all interfaces on the port
    sock.bind(("", MCAST_PORT))

    # Tell the OS to join the multicast group SPECIFICALLY on the University network card
    mreq = struct.pack(
        "4s4s", socket.inet_aton(MCAST_GRP), socket.inet_aton(RECEIVER_IP)
    )
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

    print(
        f"Listening for multicast on {MCAST_GRP}:{MCAST_PORT} via interface {RECEIVER_IP}..."
    )
    try:
        while True:
            data, address = sock.recvfrom(BUFFER_SIZE)
            print(
                f"Received from {address[0]}:{address[1]} -> '{data.decode('utf-8')}'"
            )
    except KeyboardInterrupt:
        print("\nReceiver stopped.")
    finally:
        sock.close()


if __name__ == "__main__":
    start_receiver()
