#include <Arduino.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <Ed25519.h>
#include <esp_eap_client.h>
#include <esp_random.h>
#include <esp_timer.h>

#include "crypto_util.h"

#ifndef WIFI_SSID
#error "Set WIFI_SSID in platformio.ini build_flags"
#endif
#ifndef WIFI_PASSWORD
#error "Set WIFI_PASSWORD in platformio.ini build_flags"
#endif
#ifndef TRACKER_SIGNING_PRIVATE_KEY_B64
#error "Set TRACKER_SIGNING_PRIVATE_KEY_B64 in platformio.ini build_flags"
#endif

static const uint16_t TRACKER_UDP_PORT = 5000;
static const uint16_t PEER_UDP_PORT = 5001;
static const size_t MAX_DATAGRAM = 1200;
static const uint32_t CHALLENGE_TTL_MS = 10000;
static const uint32_t CHECK_RATE_MS = 10000;
static const uint32_t DEFAULT_RATE_MS = 1000;
static const uint32_t RECENT_CONTACT_MS = 600000;
static const uint32_t RETRY_AFTER_MS = 30000;
static const size_t CHALLENGE_SLOTS = 64;
static const size_t MAP_LIMIT = 64;
static const size_t RATE_SLOTS = 512;
static const size_t TX_SLOTS = 32;
static const size_t MAX_ENTRIES_PER_CHUNK = 5;
static const size_t ARENA_BYTES = 64 * 1024;

struct __attribute__((packed)) DeviceRecord {
  uint8_t signingKey[32];
  uint8_t encryptionKey[32];
  uint32_t ipv4;
  uint16_t port;
  uint32_t subnet;
  uint8_t prefix;
  uint8_t isSupernode;
  uint32_t firstSeq;
  uint32_t lastSeq;
  uint64_t lastContactMs;
};

struct ChallengeSlot {
  bool used = false;
  bool consumed = false;
  uint32_t ipv4 = 0;
  uint16_t port = 0;
  char requestNonce[40] = {0};
  uint8_t publicKey[32] = {0};
  uint8_t challenge[16] = {0};
  uint64_t expiresAtMs = 0;
  uint32_t seq = 0;
  uint32_t confirmFingerprint = 0;
  char cachedResponse[MAX_DATAGRAM] = {0};
  size_t cachedLength = 0;
};

struct SubnetEntry {
  bool used = false;
  uint32_t subnet = 0;
  uint8_t prefix = 0;
  char publicId[48] = {0};
  char address[64] = {0};
};

struct RateSlot {
  uint32_t ipv4 = 0;
  uint16_t kind = 0;
  uint64_t lastMs = 0;
};

struct TxFrame {
  bool used = false;
  char data[MAX_DATAGRAM] = {0};
  size_t length = 0;
  IPAddress address = IPAddress(0, 0, 0, 0);
  uint16_t port = 0;
  uint64_t dueMs = 0;
};

struct Recipient {
  uint32_t ipv4 = 0;
  uint16_t port = 0;
};

static WiFiUDP udp;
static uint8_t trackerPrivate[32] = {0};
static uint8_t trackerPublic[32] = {0};
static char trackerPublicId[48] = {0};

static DeviceRecord* registry = nullptr;
static size_t registryCapacity = 0;
static size_t registryUsed = 0;
static uint32_t nextFirstSeq = 1;
static ChallengeSlot challenges[CHALLENGE_SLOTS];
static SubnetEntry subnetMap[MAP_LIMIT];
static RateSlot rateSlots[RATE_SLOTS];
static TxFrame txQueue[TX_SLOTS];
static uint32_t trackerBootId = 0;
static uint32_t mapEpoch = 1;
static uint8_t receiveBuffer[MAX_DATAGRAM + 1] = {0};

static uint64_t nowMs() { return static_cast<uint64_t>(esp_timer_get_time()) / 1000ULL; }

static IPAddress toAddress(uint32_t ipv4) {
  return IPAddress((ipv4 >> 24) & 0xFF, (ipv4 >> 16) & 0xFF, (ipv4 >> 8) & 0xFF, ipv4 & 0xFF);
}

static uint32_t toIpv4(const IPAddress& address) {
  return (static_cast<uint32_t>(address[0]) << 24) |
         (static_cast<uint32_t>(address[1]) << 16) |
         (static_cast<uint32_t>(address[2]) << 8) |
         static_cast<uint32_t>(address[3]);
}

static bool parseIpv4(const char* text, uint32_t* out) {
  IPAddress parsed;
  if (!parsed.fromString(text)) return false;
  *out = toIpv4(parsed);
  return true;
}

static void formatIpv4(uint32_t ipv4, char* out, size_t capacity) {
  snprintf(out, capacity, "%u.%u.%u.%u", (ipv4 >> 24) & 0xFF, (ipv4 >> 16) & 0xFF,
           (ipv4 >> 8) & 0xFF, ipv4 & 0xFF);
}

static void formatAddress(uint32_t ipv4, uint16_t port, char* out, size_t capacity) {
  char ip[16];
  formatIpv4(ipv4, ip, sizeof(ip));
  snprintf(out, capacity, "%s:%u", ip, port);
}

static bool validPrefix(int prefix) { return prefix >= 8 && prefix <= 30; }

static uint32_t netMask(uint8_t prefix) {
  if (prefix == 0) return 0;
  return prefix == 32 ? 0xFFFFFFFFu : (0xFFFFFFFFu << (32 - prefix));
}

static bool hostBitsZero(uint32_t subnet, uint8_t prefix) {
  uint32_t mask = netMask(prefix);
  return (subnet & mask) == subnet;
}

static bool sourceInSubnet(uint32_t ipv4, uint32_t subnet, uint8_t prefix) {
  uint32_t mask = netMask(prefix);
  return (ipv4 & mask) == (subnet & mask);
}

static bool reservedNetwork(uint32_t ipv4) {
  uint8_t first = (ipv4 >> 24) & 0xFF;
  uint8_t second = (ipv4 >> 16) & 0xFF;
  if (first == 0 || first == 127) return true;
  if (first == 169 && second == 254) return true;
  if (first >= 224) return true;
  return false;
}

static uint32_t hashBytes(const uint8_t* data, size_t length) {
  uint32_t hash = 2166136261u;
  for (size_t i = 0; i < length; i++) {
    hash ^= data[i];
    hash *= 16777619u;
  }
  return hash;
}

static bool slotEmpty(const DeviceRecord& record) {
  for (size_t i = 0; i < sizeof(record.signingKey); i++) {
    if (record.signingKey[i] != 0) return false;
  }
  return true;
}

static size_t registryHome(const uint8_t* key) { return hashBytes(key, 32) % registryCapacity; }

static void clearSubnetIfEmpty(uint32_t subnet);

static DeviceRecord* findRegistrySlot(const uint8_t* key, size_t* index = nullptr) {
  if (registry == nullptr || registryCapacity == 0) return nullptr;
  size_t start = registryHome(key);
  for (size_t probe = 0; probe < registryCapacity; probe++) {
    size_t slot = (start + probe) % registryCapacity;
    if (slotEmpty(registry[slot])) return nullptr;
    if (memcmp(registry[slot].signingKey, key, 32) == 0) {
      if (index != nullptr) *index = slot;
      return &registry[slot];
    }
  }
  return nullptr;
}

static void removeRegistryAt(size_t index) {
  registry[index] = DeviceRecord{};
  registryUsed--;
  size_t hole = index;
  for (size_t probe = 0; probe < registryCapacity; probe++) {
    size_t next = (hole + 1) % registryCapacity;
    if (slotEmpty(registry[next])) return;
    uint8_t nextKey[32];
    memcpy(nextKey, registry[next].signingKey, 32);
    size_t home = registryHome(nextKey);
    // Move the successor only while the hole still lies on its probe chain.
    bool movable = home <= next ? (home <= hole && hole <= next)
                                : (hole >= home || hole <= next);
    if (!movable) return;
    registry[hole] = registry[next];
    registry[next] = DeviceRecord{};
    hole = next;
  }
}

static DeviceRecord* acquireRegistrySlot(const uint8_t* key, bool* created) {
  size_t index = 0;
  DeviceRecord* existing = findRegistrySlot(key, &index);
  if (existing != nullptr) {
    *created = false;
    return existing;
  }
  size_t start = registryHome(key);
  for (size_t probe = 0; probe < registryCapacity; probe++) {
    size_t slot = (start + probe) % registryCapacity;
    if (slotEmpty(registry[slot])) {
      *created = true;
      registryUsed++;
      return &registry[slot];
    }
  }
  size_t victim = registryCapacity;
  uint64_t oldest = UINT64_MAX;
  for (size_t slot = 0; slot < registryCapacity; slot++) {
    if (registry[slot].isSupernode) continue;
    if (registry[slot].lastContactMs < oldest) {
      oldest = registry[slot].lastContactMs;
      victim = slot;
    }
  }
  if (victim == registryCapacity) return nullptr;
  uint32_t victimSubnet = registry[victim].subnet;
  removeRegistryAt(victim);
  clearSubnetIfEmpty(victimSubnet);
  for (size_t probe = 0; probe < registryCapacity; probe++) {
    size_t slot = (start + probe) % registryCapacity;
    if (slotEmpty(registry[slot])) {
      *created = true;
      registryUsed++;
      return &registry[slot];
    }
  }
  return nullptr;
}

static SubnetEntry* findSubnetEntry(uint32_t subnet) {
  for (size_t i = 0; i < MAP_LIMIT; i++) {
    if (subnetMap[i].used && subnetMap[i].subnet == subnet) return &subnetMap[i];
  }
  return nullptr;
}

static void clearSubnetIfEmpty(uint32_t subnet) {
  for (size_t i = 0; i < registryCapacity; i++) {
    if (!slotEmpty(registry[i]) && registry[i].subnet == subnet) return;
  }
  SubnetEntry* entry = findSubnetEntry(subnet);
  if (entry != nullptr) *entry = SubnetEntry{};
}

static SubnetEntry* ensureSubnetEntry(uint32_t subnet, uint8_t prefix, bool* created) {
  SubnetEntry* existing = findSubnetEntry(subnet);
  if (existing != nullptr) {
    *created = false;
    return existing;
  }
  for (size_t i = 0; i < MAP_LIMIT; i++) {
    if (!subnetMap[i].used) {
      subnetMap[i] = SubnetEntry{};
      subnetMap[i].used = true;
      subnetMap[i].subnet = subnet;
      subnetMap[i].prefix = prefix;
      *created = true;
      return &subnetMap[i];
    }
  }
  return nullptr;
}

static bool rateAllowed(uint32_t ipv4, const char* kind) {
  uint16_t kindHash = static_cast<uint16_t>(hashBytes((const uint8_t*)kind, strlen(kind)));
  uint64_t time = nowMs();
  uint32_t window = strcmp(kind, "supernode-check") == 0 ? CHECK_RATE_MS : DEFAULT_RATE_MS;
  for (size_t i = 0; i < RATE_SLOTS; i++) {
    if (rateSlots[i].ipv4 == ipv4 && rateSlots[i].kind == kindHash) {
      if (time - rateSlots[i].lastMs < window) return false;
      rateSlots[i].lastMs = time;
      return true;
    }
  }
  size_t target = 0;
  uint64_t oldest = UINT64_MAX;
  for (size_t i = 0; i < RATE_SLOTS; i++) {
    if (rateSlots[i].ipv4 == 0 || rateSlots[i].lastMs < oldest) {
      target = i;
      oldest = rateSlots[i].lastMs;
    }
  }
  rateSlots[target].ipv4 = ipv4;
  rateSlots[target].kind = kindHash;
  rateSlots[target].lastMs = time;
  return true;
}

static void sendRaw(const char* data, size_t length, IPAddress address, uint16_t port) {
  if (length == 0 || length > MAX_DATAGRAM) return;
  udp.beginPacket(address, port);
  udp.write((const uint8_t*)data, length);
  udp.endPacket();
}

static void enqueueTx(const char* data, size_t length, IPAddress address, uint16_t port, uint64_t dueMs) {
  if (length == 0 || length > MAX_DATAGRAM) return;
  for (size_t i = 0; i < TX_SLOTS; i++) {
    if (!txQueue[i].used) {
      txQueue[i].used = true;
      memcpy(txQueue[i].data, data, length);
      txQueue[i].data[length] = 0;
      txQueue[i].length = length;
      txQueue[i].address = address;
      txQueue[i].port = port;
      txQueue[i].dueMs = dueMs;
      return;
    }
  }
  // Queue full: the oldest frame is the next one due.
  size_t oldest = 0;
  for (size_t i = 1; i < TX_SLOTS; i++) {
    if (txQueue[i].dueMs < txQueue[oldest].dueMs) oldest = i;
  }
  memcpy(txQueue[oldest].data, data, length);
  txQueue[oldest].data[length] = 0;
  txQueue[oldest].length = length;
  txQueue[oldest].address = address;
  txQueue[oldest].port = port;
  txQueue[oldest].dueMs = dueMs;
}

static void flushTx() {
  uint64_t time = nowMs();
  for (size_t i = 0; i < TX_SLOTS; i++) {
    if (!txQueue[i].used || txQueue[i].dueMs > time) continue;
    sendRaw(txQueue[i].data, txQueue[i].length, txQueue[i].address, txQueue[i].port);
    txQueue[i].used = false;
  }
}

static bool signAndSerialize(StaticJsonDocument<2048>& document, char* output, size_t capacity, size_t* length) {
  char canonical[MAX_DATAGRAM] = {0};
  size_t canonicalLength = 0;
  if (!canonicalJson(document.as<JsonVariantConst>(), true, canonical, sizeof(canonical), &canonicalLength)) {
    return false;
  }
  uint8_t signature[64] = {0};
  Ed25519::sign(signature, trackerPrivate, trackerPublic, (const uint8_t*)canonical, canonicalLength);
  String signatureB64 = b64Encode(signature, sizeof(signature));
  if (signatureB64.length() == 0) return false;
  document["signature"] = signatureB64.c_str();
  return canonicalJson(document.as<JsonVariantConst>(), false, output, capacity, length);
}

static bool signAndSend(StaticJsonDocument<2048>& document, IPAddress address, uint16_t port) {
  char output[MAX_DATAGRAM] = {0};
  size_t length = 0;
  if (!signAndSerialize(document, output, sizeof(output), &length)) return false;
  enqueueTx(output, length, address, port, nowMs());
  return true;
}

static void fillTrackerEnvelope(StaticJsonDocument<2048>& document, const char* type, const char* nonce) {
  document["application"] = "educhat";
  document["version"] = 1;
  document["message_type"] = type;
  document["message_id"] = uuidV4().c_str();
  document["public_id"] = trackerPublicId;
  if (nonce != nullptr && nonce[0] != 0) document["request_nonce"] = nonce;
}

static void broadcastTrackerReset() {
  StaticJsonDocument<2048> document;
  fillTrackerEnvelope(document, "tracker-reset", nullptr);
  document["reset_id"] = uuidV4().c_str();
  document["tracker_boot_id"] = trackerBootId;
  char output[MAX_DATAGRAM] = {0};
  size_t length = 0;
  if (!signAndSerialize(document, output, sizeof(output), &length)) return;
  IPAddress broadcast(255, 255, 255, 255);
  uint64_t time = nowMs();
  for (uint8_t attempt = 0; attempt < 3; attempt++) {
    enqueueTx(output, length, broadcast, TRACKER_UDP_PORT, time + attempt * 200ULL);
    enqueueTx(output, length, broadcast, PEER_UDP_PORT, time + attempt * 200ULL);
  }
}

static bool acceptEnvelope(JsonObjectConst object, const char* expectedType, IPAddress source, uint16_t port) {
  if (strcmp(object["application"] | "", "educhat") != 0) return false;
  if ((object["version"] | 0) != 1) return false;
  if (strcmp(object["message_type"] | "", expectedType) != 0) return false;
  if (strlen(object["message_id"] | "") == 0) return false;
  if (!object.containsKey("timestamp_ms") || (object["seq"] | 0) < 1) return false;
  if (port != PEER_UDP_PORT) return false;
  // The 10-second challenge table already bounds confirms, and an identical
  // confirm retry must not be dropped by the short request rate window.
  if (strcmp(expectedType, "connection-confirm") != 0 &&
      !rateAllowed(toIpv4(source), expectedType)) {
    return false;
  }

  uint8_t publicKey[32] = {0};
  uint8_t signature[64] = {0};
  size_t publicLength = 0;
  size_t signatureLength = 0;
  if (!b64Decode(String(object["public_id"] | ""), publicKey, sizeof(publicKey), &publicLength) || publicLength != 32) {
    return false;
  }
  if (!b64Decode(String(object["signature"] | ""), signature, sizeof(signature), &signatureLength) || signatureLength != 64) {
    return false;
  }
  char canonical[MAX_DATAGRAM] = {0};
  size_t canonicalLength = 0;
  if (!canonicalJson(object, true, canonical, sizeof(canonical), &canonicalLength)) return false;
  return Ed25519::verify(signature, publicKey, (const uint8_t*)canonical, canonicalLength);
}

static uint32_t confirmFingerprint(const uint8_t* publicKey, const uint8_t* encryptionKey,
                                   const uint8_t* challenge, uint32_t subnet, uint8_t prefix,
                                   uint16_t port, uint32_t seq) {
  uint8_t material[32 + 32 + 16 + 4 + 1 + 2 + 4];
  size_t pos = 0;
  memcpy(material + pos, publicKey, 32); pos += 32;
  memcpy(material + pos, encryptionKey, 32); pos += 32;
  memcpy(material + pos, challenge, 16); pos += 16;
  memcpy(material + pos, &subnet, 4); pos += 4;
  material[pos++] = prefix;
  memcpy(material + pos, &port, 2); pos += 2;
  memcpy(material + pos, &seq, 4); pos += 4;
  return hashBytes(material, pos);
}

static ChallengeSlot* findChallenge(uint32_t ipv4, const char* nonce, const uint8_t* publicKey,
                                    const uint8_t* challenge) {
  for (size_t i = 0; i < CHALLENGE_SLOTS; i++) {
    ChallengeSlot& slot = challenges[i];
    if (!slot.used || slot.expiresAtMs <= nowMs()) continue;
    if (slot.ipv4 != ipv4 || strcmp(slot.requestNonce, nonce) != 0) continue;
    if (memcmp(slot.publicKey, publicKey, 32) != 0) continue;
    if (memcmp(slot.challenge, challenge, 16) == 0) return &slot;
  }
  return nullptr;
}

static void handleConnectionRequest(JsonObjectConst object, IPAddress source, uint16_t port) {
  if (!acceptEnvelope(object, "connection-request", source, port)) return;
  const char* nonce = object["request_nonce"] | "";
  if (strlen(nonce) == 0) return;
  uint8_t publicKey[32] = {0};
  size_t keyLength = 0;
  if (!b64Decode(String(object["public_id"] | ""), publicKey, sizeof(publicKey), &keyLength) || keyLength != 32) return;

  size_t target = 0;
  uint64_t oldest = UINT64_MAX;
  for (size_t i = 0; i < CHALLENGE_SLOTS; i++) {
    if (!challenges[i].used || challenges[i].expiresAtMs <= nowMs()) {
      target = i;
      oldest = 0;
      break;
    }
    if (challenges[i].expiresAtMs < oldest) {
      oldest = challenges[i].expiresAtMs;
      target = i;
    }
  }
  ChallengeSlot& slot = challenges[target];
  slot = ChallengeSlot{};
  slot.used = true;
  slot.ipv4 = toIpv4(source);
  slot.port = port;
  strlcpy(slot.requestNonce, nonce, sizeof(slot.requestNonce));
  memcpy(slot.publicKey, publicKey, 32);
  esp_fill_random(slot.challenge, sizeof(slot.challenge));
  slot.expiresAtMs = nowMs() + CHALLENGE_TTL_MS;

  String challengeB64 = b64Encode(slot.challenge, sizeof(slot.challenge));
  StaticJsonDocument<2048> response;
  fillTrackerEnvelope(response, "connection-challenge", nonce);
  response["challenge"] = challengeB64.c_str();
  response["expires_in_ms"] = CHALLENGE_TTL_MS;
  response["map_epoch"] = mapEpoch;
  response["tracker_boot_id"] = trackerBootId;
  signAndSend(response, source, port);
}

static void sendRegistryFull(const char* nonce, const char* reason, IPAddress source, uint16_t port) {
  StaticJsonDocument<2048> response;
  fillTrackerEnvelope(response, "registry-full", nonce);
  response["reason"] = reason;
  response["retry_after_ms"] = RETRY_AFTER_MS;
  response["registry_capacity"] = registryCapacity;
  response["registry_used"] = registryUsed;
  response["tracker_boot_id"] = trackerBootId;
  signAndSend(response, source, port);
}

struct MapSnapshot {
  uint32_t subnet = 0;
  char subnetText[16] = {0};
  char publicId[48] = {0};
  char address[64] = {0};
};

static void sendSupernodeUpdates(const char* reason, uint32_t affectedSubnet,
                                 const char* nonce, IPAddress requester, uint16_t requesterPort,
                                 bool fullMap) {
  MapSnapshot snapshots[MAP_LIMIT];
  size_t count = 0;
  if (fullMap) {
    for (size_t i = 0; i < MAP_LIMIT && count < MAP_LIMIT; i++) {
      if (!subnetMap[i].used || subnetMap[i].publicId[0] == 0) continue;
      snapshots[count].subnet = subnetMap[i].subnet;
      formatIpv4(subnetMap[i].subnet, snapshots[count].subnetText, sizeof(snapshots[count].subnetText));
      strlcpy(snapshots[count].publicId, subnetMap[i].publicId, sizeof(snapshots[count].publicId));
      strlcpy(snapshots[count].address, subnetMap[i].address, sizeof(snapshots[count].address));
      count++;
    }
  } else {
    SubnetEntry* entry = findSubnetEntry(affectedSubnet);
    if (entry != nullptr && entry->publicId[0] != 0) {
      snapshots[0].subnet = entry->subnet;
      formatIpv4(entry->subnet, snapshots[0].subnetText, sizeof(snapshots[0].subnetText));
      strlcpy(snapshots[0].publicId, entry->publicId, sizeof(snapshots[0].publicId));
      strlcpy(snapshots[0].address, entry->address, sizeof(snapshots[0].address));
      count = 1;
    }
  }
  size_t chunkCount = count == 0 ? 1 : (count + MAX_ENTRIES_PER_CHUNK - 1) / MAX_ENTRIES_PER_CHUNK;
  String updateId = uuidV4();
  char selector[16];
  if (fullMap) {
    strlcpy(selector, "*", sizeof(selector));
  } else {
    formatIpv4(affectedSubnet, selector, sizeof(selector));
  }

  Recipient recipients[2 * MAP_LIMIT + 2];
  size_t recipientCount = 0;
  auto addRecipient = [&](uint32_t ipv4, uint16_t port) {
    if (ipv4 == 0) return;
    for (size_t i = 0; i < recipientCount; i++) {
      if (recipients[i].ipv4 == ipv4 && recipients[i].port == port) return;
    }
    if (recipientCount < sizeof(recipients) / sizeof(recipients[0])) {
      recipients[recipientCount].ipv4 = ipv4;
      recipients[recipientCount].port = port;
      recipientCount++;
    }
  };
  addRecipient(toIpv4(requester), requesterPort);
  for (size_t i = 0; i < registryCapacity; i++) {
    if (slotEmpty(registry[i])) continue;
    if (registry[i].isSupernode || (!fullMap && registry[i].subnet == affectedSubnet)) {
      addRecipient(registry[i].ipv4, registry[i].port);
    }
  }

  uint64_t time = nowMs();
  for (size_t chunk = 0; chunk < chunkCount; chunk++) {
    StaticJsonDocument<2048> document;
    fillTrackerEnvelope(document, "supernode-update", nonce);
    document["update_id"] = updateId.c_str();
    document["tracker_boot_id"] = trackerBootId;
    document["map_epoch"] = mapEpoch;
    document["subnet"] = selector;
    document["chunk_index"] = chunk;
    document["chunk_count"] = chunkCount;
    document["reason"] = reason;
    JsonObject entries = document.createNestedObject("entries");
    for (size_t i = 0; i < MAX_ENTRIES_PER_CHUNK; i++) {
      size_t index = chunk * MAX_ENTRIES_PER_CHUNK + i;
      if (index >= count) break;
      JsonObject entry = entries.createNestedObject(snapshots[index].subnetText);
      entry["public_id"] = snapshots[index].publicId;
      entry["address"] = snapshots[index].address;
    }
    char output[MAX_DATAGRAM] = {0};
    size_t length = 0;
    if (!signAndSerialize(document, output, sizeof(output), &length)) continue;
    for (size_t i = 0; i < recipientCount; i++) {
      enqueueTx(output, length, toAddress(recipients[i].ipv4), recipients[i].port,
                time + static_cast<uint64_t>(chunk) * 50ULL);
    }
  }
}

static void handleConnectionConfirm(JsonObjectConst object, IPAddress source, uint16_t port) {
  if (!acceptEnvelope(object, "connection-confirm", source, port)) return;
  const char* nonce = object["request_nonce"] | "";
  if (strlen(nonce) == 0) return;
  uint8_t publicKey[32] = {0};
  uint8_t challengeBytes[16] = {0};
  uint8_t encryptionKey[32] = {0};
  size_t keyLength = 0;
  size_t challengeLength = 0;
  size_t encryptionLength = 0;
  if (!b64Decode(String(object["public_id"] | ""), publicKey, sizeof(publicKey), &keyLength) || keyLength != 32) return;
  if (!b64Decode(String(object["challenge"] | ""), challengeBytes, sizeof(challengeBytes), &challengeLength) || challengeLength != 16) return;
  if (!b64Decode(String(object["encryption_key"] | ""), encryptionKey, sizeof(encryptionKey), &encryptionLength) || encryptionLength != 32) return;
  uint32_t seq = static_cast<uint32_t>(object["seq"] | 0);

  ChallengeSlot* slot = findChallenge(toIpv4(source), nonce, publicKey, challengeBytes);
  if (slot == nullptr) return;
  if (slot->consumed) {
    uint32_t retrySubnet = 0;
    int retryPrefix = object["prefix"] | 0;
    uint32_t retryFingerprint = 0;
    if (slot->seq == seq && validPrefix(retryPrefix) &&
        parseIpv4(object["subnet"] | "", &retrySubnet)) {
      retryFingerprint = confirmFingerprint(publicKey, encryptionKey, challengeBytes, retrySubnet,
                                           static_cast<uint8_t>(retryPrefix), port, seq);
    }
    if (retryFingerprint == slot->confirmFingerprint && slot->cachedLength > 0) {
      sendRaw(slot->cachedResponse, slot->cachedLength, source, port);
    }
    return;
  }

  uint32_t subnet = 0;
  int prefix = object["prefix"] | 0;
  if (!validPrefix(prefix) || !parseIpv4(object["subnet"] | "", &subnet)) return;
  uint32_t fingerprint = confirmFingerprint(publicKey, encryptionKey, challengeBytes, subnet,
                                            static_cast<uint8_t>(prefix), port, seq);
  if (!hostBitsZero(subnet, static_cast<uint8_t>(prefix)) || reservedNetwork(subnet)) return;
  if (!sourceInSubnet(toIpv4(source), subnet, static_cast<uint8_t>(prefix))) return;
  if ((object["listen_port"] | 0) != PEER_UDP_PORT) return;

  DeviceRecord* existing = findRegistrySlot(publicKey);
  if (existing != nullptr && seq <= existing->lastSeq) return;
  bool created = false;
  bool subnetCreated = false;
  SubnetEntry* subnetEntry = ensureSubnetEntry(subnet, static_cast<uint8_t>(prefix), &subnetCreated);
  if (subnetEntry == nullptr) {
    sendRegistryFull(nonce, "subnet-limit", source, port);
    return;
  }
  DeviceRecord* device = acquireRegistrySlot(publicKey, &created);
  if (device == nullptr) {
    if (subnetCreated) *subnetEntry = SubnetEntry{};
    sendRegistryFull(nonce, "arena-full", source, port);
    return;
  }

  if (created) device->firstSeq = nextFirstSeq++;
  memcpy(device->signingKey, publicKey, 32);
  memcpy(device->encryptionKey, encryptionKey, 32);
  device->ipv4 = toIpv4(source);
  device->port = port;
  device->subnet = subnet;
  device->prefix = static_cast<uint8_t>(prefix);
  device->lastSeq = seq;
  device->lastContactMs = nowMs();

  bool elected = subnetEntry->publicId[0] == 0;
  if (elected) {
    device->isSupernode = 1;
    String publicB64 = b64Encode(publicKey, 32);
    strlcpy(subnetEntry->publicId, publicB64.c_str(), sizeof(subnetEntry->publicId));
    formatAddress(device->ipv4, port, subnetEntry->address, sizeof(subnetEntry->address));
    mapEpoch++;
  } else {
    device->isSupernode = 0;
  }

  StaticJsonDocument<2048> response;
  fillTrackerEnvelope(response, "connection-response", nonce);
  response["role"] = device->isSupernode ? "supernode" : "user";
  char subnetText[16];
  formatIpv4(subnet, subnetText, sizeof(subnetText));
  response["subnet"] = subnetText;
  if (subnetEntry->publicId[0] != 0) {
    JsonObject local = response.createNestedObject("local_supernode");
    local["public_id"] = subnetEntry->publicId;
    local["address"] = subnetEntry->address;
  } else {
    response["local_supernode"] = nullptr;
  }
  response["map_epoch"] = mapEpoch;
  response["tracker_boot_id"] = trackerBootId;
  response["registry_capacity"] = registryCapacity;
  response["registry_used"] = registryUsed;

  char output[MAX_DATAGRAM] = {0};
  size_t outputLength = 0;
  if (signAndSerialize(response, output, sizeof(output), &outputLength)) {
    slot->seq = seq;
    slot->confirmFingerprint = fingerprint;
    slot->consumed = true;
    memcpy(slot->cachedResponse, output, outputLength);
    slot->cachedResponse[outputLength] = 0;
    slot->cachedLength = outputLength;
    enqueueTx(output, outputLength, source, port, nowMs());
  }
  if (elected) sendSupernodeUpdates("elected", subnet, nullptr, source, port, false);
}

static void handleLookupRequest(JsonObjectConst object, IPAddress source, uint16_t port) {
  if (!acceptEnvelope(object, "lookup-request", source, port)) return;
  const char* nonce = object["request_nonce"] | "";
  const char* targetId = object["target_id"] | "";
  if (strlen(nonce) == 0 || strlen(targetId) == 0) return;
  uint8_t requesterKey[32] = {0};
  size_t requesterLength = 0;
  if (b64Decode(String(object["public_id"] | ""), requesterKey, sizeof(requesterKey), &requesterLength) && requesterLength == 32) {
    DeviceRecord* requester = findRegistrySlot(requesterKey);
    if (requester != nullptr) requester->lastContactMs = nowMs();
  }

  uint8_t targetKey[32] = {0};
  size_t targetLength = 0;
  StaticJsonDocument<2048> response;
  fillTrackerEnvelope(response, "lookup-response", nonce);
  response["tracker_boot_id"] = trackerBootId;
  if (!b64Decode(String(targetId), targetKey, sizeof(targetKey), &targetLength) || targetLength != 32) {
    response["found"] = false;
    signAndSend(response, source, port);
    return;
  }
  DeviceRecord* target = findRegistrySlot(targetKey);
  if (target == nullptr) {
    response["found"] = false;
    signAndSend(response, source, port);
    return;
  }
  uint64_t lastContactAge = nowMs() - target->lastContactMs;
  target->lastContactMs = nowMs();
  char address[64];
  char subnetText[16];
  formatAddress(target->ipv4, target->port, address, sizeof(address));
  formatIpv4(target->subnet, subnetText, sizeof(subnetText));
  response["found"] = true;
  response["target_id"] = targetId;
  response["encryption_key"] = b64Encode(target->encryptionKey, 32).c_str();
  response["address"] = address;
  response["subnet"] = subnetText;
  response["is_supernode"] = target->isSupernode != 0;
  response["last_contact_age_ms"] = lastContactAge;
  signAndSend(response, source, port);
}

static void handleSupernodeCheck(JsonObjectConst object, IPAddress source, uint16_t port) {
  if (!acceptEnvelope(object, "supernode-check", source, port)) return;
  const char* nonce = object["request_nonce"] | "";
  const char* suspectId = object["supernode_id"] | "";
  if (strlen(nonce) == 0 || strlen(suspectId) == 0) return;
  uint8_t requesterKey[32] = {0};
  size_t requesterLength = 0;
  if (!b64Decode(String(object["public_id"] | ""), requesterKey, sizeof(requesterKey), &requesterLength) || requesterLength != 32) return;
  DeviceRecord* requester = findRegistrySlot(requesterKey);
  if (requester == nullptr) return;
  requester->lastContactMs = nowMs();
  uint32_t subnet = requester->subnet;
  SubnetEntry* entry = findSubnetEntry(subnet);
  if (entry == nullptr || strcmp(entry->publicId, suspectId) != 0) {
    StaticJsonDocument<2048> response;
    fillTrackerEnvelope(response, "supernode-check-response", nonce);
    response["alive"] = true;
    response["supernode_id"] = suspectId;
    response["map_epoch"] = mapEpoch;
    response["tracker_boot_id"] = trackerBootId;
    if (entry != nullptr && entry->publicId[0] != 0) {
      JsonObject local = response.createNestedObject("local_supernode");
      local["public_id"] = entry->publicId;
      local["address"] = entry->address;
    } else {
      response["local_supernode"] = nullptr;
    }
    signAndSend(response, source, port);
    return;
  }

  StaticJsonDocument<2048> response;
  fillTrackerEnvelope(response, "supernode-check-response", nonce);
  response["alive"] = false;
  response["supernode_id"] = suspectId;
  response["map_epoch"] = mapEpoch;
  response["local_supernode"] = nullptr;
  response["tracker_boot_id"] = trackerBootId;
  signAndSend(response, source, port);

  uint8_t suspectKey[32] = {0};
  size_t suspectLength = 0;
  DeviceRecord* failed = nullptr;
  if (b64Decode(String(suspectId), suspectKey, sizeof(suspectKey), &suspectLength) && suspectLength == 32) {
    failed = findRegistrySlot(suspectKey);
  }
  if (failed != nullptr) failed->isSupernode = 0;
  *entry = SubnetEntry{};
  entry->used = true;
  entry->subnet = subnet;
  entry->prefix = requester->prefix;
  mapEpoch++;

  DeviceRecord* candidate = nullptr;
  for (size_t i = 0; i < registryCapacity; i++) {
    if (slotEmpty(registry[i]) || registry[i].subnet != subnet || registry[i].isSupernode) continue;
    if (failed != nullptr && memcmp(registry[i].signingKey, failed->signingKey, 32) == 0) continue;
    if (candidate == nullptr || registry[i].firstSeq < candidate->firstSeq ||
        (registry[i].firstSeq == candidate->firstSeq &&
         memcmp(registry[i].signingKey, candidate->signingKey, 32) < 0)) {
      candidate = &registry[i];
    }
  }
  if (candidate != nullptr) {
    candidate->isSupernode = 1;
    String candidateB64 = b64Encode(candidate->signingKey, 32);
    strlcpy(entry->publicId, candidateB64.c_str(), sizeof(entry->publicId));
    formatAddress(candidate->ipv4, candidate->port, entry->address, sizeof(entry->address));
    sendSupernodeUpdates("elected", subnet, nullptr, source, port, false);
  } else {
    sendSupernodeUpdates("subnet-empty", subnet, nullptr, source, port, false);
  }
}

static void handleMapRequest(JsonObjectConst object, IPAddress source, uint16_t port) {
  if (!acceptEnvelope(object, "map-request", source, port)) return;
  const char* nonce = object["request_nonce"] | "";
  if (strlen(nonce) == 0) return;
  uint8_t requesterKey[32] = {0};
  size_t requesterLength = 0;
  if (!b64Decode(String(object["public_id"] | ""), requesterKey, sizeof(requesterKey), &requesterLength) || requesterLength != 32) return;
  DeviceRecord* requester = findRegistrySlot(requesterKey);
  if (requester == nullptr) return;
  requester->lastContactMs = nowMs();
  sendSupernodeUpdates("map-request", requester->subnet, nonce, source, port, true);
}

static void handlePacket(size_t length, IPAddress source, uint16_t port) {
  if (length == 0 || length > MAX_DATAGRAM) return;
  receiveBuffer[length] = 0;
  StaticJsonDocument<2048> document;
  if (deserializeJson(document, (char*)receiveBuffer, length) != DeserializationError::Ok) return;
  JsonObjectConst object = document.as<JsonObjectConst>();
  const char* type = object["message_type"] | "";
  if (strcmp(type, "connection-request") == 0) {
    handleConnectionRequest(object, source, port);
  } else if (strcmp(type, "connection-confirm") == 0) {
    handleConnectionConfirm(object, source, port);
  } else if (strcmp(type, "lookup-request") == 0) {
    handleLookupRequest(object, source, port);
  } else if (strcmp(type, "supernode-check") == 0) {
    handleSupernodeCheck(object, source, port);
  } else if (strcmp(type, "map-request") == 0) {
    handleMapRequest(object, source, port);
  }
}

static bool connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  if (strlen(WIFI_EAP_IDENTITY) > 0) {
    esp_eap_client_set_identity((const uint8_t*)WIFI_EAP_IDENTITY, strlen(WIFI_EAP_IDENTITY));
    esp_eap_client_set_username((const uint8_t*)WIFI_EAP_USERNAME, strlen(WIFI_EAP_USERNAME));
    esp_eap_client_set_password((const uint8_t*)WIFI_EAP_PASSWORD, strlen(WIFI_EAP_PASSWORD));
    esp_eap_client_set_ttls_phase2_method(ESP_EAP_TTLS_PHASE2_MSCHAPV2);
  }
  WiFi.begin(WIFI_SSID, strlen(WIFI_EAP_IDENTITY) > 0 ? "" : WIFI_PASSWORD);
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(250);
  }
  return WiFi.status() == WL_CONNECTED;
}

static void allocateRegistry() {
  size_t bytes = ARENA_BYTES;
  size_t reserved = ESP.getFreeHeap() > 32768 ? ESP.getFreeHeap() - 16384 : 0;
  if (bytes > reserved) bytes = reserved;
  while (bytes >= sizeof(DeviceRecord) * 8) {
    registry = (DeviceRecord*)calloc(bytes / sizeof(DeviceRecord), sizeof(DeviceRecord));
    if (registry != nullptr) break;
    bytes /= 2;
  }
  if (registry == nullptr) {
    registryCapacity = 0;
    return;
  }
  registryCapacity = bytes / sizeof(DeviceRecord);
}

void setup() {
  Serial.begin(115200);
  delay(100);

  size_t privateLength = 0;
  if (!b64Decode(TRACKER_SIGNING_PRIVATE_KEY_B64, trackerPrivate, sizeof(trackerPrivate), &privateLength) ||
      privateLength != sizeof(trackerPrivate)) {
    Serial.println("invalid TRACKER_SIGNING_PRIVATE_KEY_B64");
    return;
  }
  Ed25519::derivePublicKey(trackerPublic, trackerPrivate);
  String publicB64 = b64Encode(trackerPublic, sizeof(trackerPublic));
  strlcpy(trackerPublicId, publicB64.c_str(), sizeof(trackerPublicId));

  trackerBootId = esp_random();
  if (trackerBootId == 0) trackerBootId = 1;
  allocateRegistry();

  if (!connectWiFi()) {
    Serial.println("Wi-Fi connection failed; retrying in loop");
  } else {
    Serial.print("tracker address: ");
    Serial.println(WiFi.localIP());
  }

  udp.begin(TRACKER_UDP_PORT);
  broadcastTrackerReset();
  Serial.printf("registry capacity: %u\n", (unsigned)registryCapacity);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) delay(500);
  int length = udp.parsePacket();
  if (length > 0 && length <= MAX_DATAGRAM) {
    IPAddress source = udp.remoteIP();
    uint16_t port = udp.remotePort();
    int read = udp.read(receiveBuffer, MAX_DATAGRAM);
    if (read > 0) handlePacket(static_cast<size_t>(read), source, port);
  } else if (length > MAX_DATAGRAM) {
    udp.flush();
  }
  flushTx();
  delay(1);
}
