struct __attribute__((packed)) PeerEntry {
    uint8_t pubKey[32];   // 32 bytes (Ed25519 public key)
    uint32_t ipv4;        // 4 bytes  (IPv4 address as a 32-bit int)
    uint16_t subnetId;    // 2 bytes  (VLAN identifier)
    uint32_t lastSeen;    // 4 bytes  (Unix timestamp)
    bool isSuperNode;     // 1 byte
}; // Total = 43 bytes per user!
