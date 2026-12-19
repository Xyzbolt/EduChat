#include "crypto_util.h"

#include <esp_random.h>
#include <mbedtls/base64.h>

String b64Encode(const uint8_t* data, size_t len) {
  size_t needed = 0;
  if (mbedtls_base64_encode(nullptr, 0, &needed, data, len) != 0) return String();
  uint8_t* buffer = (uint8_t*)malloc(needed + 4);
  if (buffer == nullptr) return String();
  size_t written = 0;
  String out;
  if (mbedtls_base64_encode(buffer, needed + 4, &written, data, len) == 0) {
    buffer[written] = 0;
    out = String((const char*)buffer);
  }
  free(buffer);
  return out;
}

bool b64Decode(const String& input, uint8_t* out, size_t outCapacity, size_t* outLen) {
  size_t written = 0;
  int result = mbedtls_base64_decode(
      out, outCapacity + 1, &written,
      (const unsigned char*)input.c_str(), input.length());
  if (result != 0) return false;
  if (outLen != nullptr) *outLen = written;
  return true;
}

static char hexDigit(uint8_t value) {
  return value < 10 ? char('0' + value) : char('a' + value - 10);
}

String uuidV4() {
  uint8_t bytes[16];
  esp_fill_random(bytes, sizeof(bytes));
  bytes[6] = (bytes[6] & 0x0F) | 0x40;
  bytes[8] = (bytes[8] & 0x3F) | 0x80;
  char out[37];
  size_t pos = 0;
  for (size_t i = 0; i < sizeof(bytes); i++) {
    if (i == 4 || i == 6 || i == 8 || i == 10) out[pos++] = '-';
    out[pos++] = hexDigit((bytes[i] >> 4) & 0x0F);
    out[pos++] = hexDigit(bytes[i] & 0x0F);
  }
  out[36] = 0;
  return String(out);
}

namespace {

class CanonicalWriter {
 public:
  CanonicalWriter(char* destination, size_t capacity)
      : destination_(destination), capacity_(capacity) {}

  bool write(JsonVariantConst value, bool skipSignature) {
    if (value.isNull()) return put("null", 4);
    if (value.is<bool>()) {
      return value.as<bool>() ? put("true", 4) : put("false", 5);
    }
    if (value.is<long long>()) {
      char number[32];
      int length = snprintf(number, sizeof(number), "%lld", value.as<long long>());
      if (length < 0 || static_cast<size_t>(length) >= sizeof(number)) return false;
      return put(number, static_cast<size_t>(length));
    }
    if (value.is<double>()) return false;
    if (value.is<const char*>()) return writeString(value.as<const char*>());
    if (value.is<JsonObjectConst>()) return writeObject(value.as<JsonObjectConst>(), skipSignature);
    if (value.is<JsonArrayConst>()) return writeArray(value.as<JsonArrayConst>(), skipSignature);
    return false;
  }

  size_t length() const { return length_; }

 private:
  char* destination_;
  size_t capacity_;
  size_t length_ = 0;

  bool put(const char* text, size_t count) {
    if (length_ + count >= capacity_) return false;
    memcpy(destination_ + length_, text, count);
    length_ += count;
    destination_[length_] = 0;
    return true;
  }

  bool writeString(const char* text) {
    if (!put("\"", 1)) return false;
    for (const unsigned char* p = (const unsigned char*)text; *p != 0; p++) {
      unsigned char ch = *p;
      if (ch == '"' || ch == '\\') {
        char escape[2] = {'\\', char(ch)};
        if (!put(escape, 2)) return false;
      } else if (ch < 0x20) {
        char escape[6];
        snprintf(escape, sizeof(escape), "\\u%04x", ch);
        if (!put(escape, 6)) return false;
      } else if (!put((const char*)&ch, 1)) {
        return false;
      }
    }
    return put("\"", 1);
  }

  bool writeObject(JsonObjectConst object, bool skipSignature) {
    const char* keys[32];
    size_t count = 0;
    for (JsonPairConst pair : object) {
      if (skipSignature && strcmp(pair.key(), "signature") == 0) continue;
      if (count >= 32) return false;
      keys[count++] = pair.key();
    }
    qsort(keys, count, sizeof(const char*), compareKeys);
    if (!put("{", 1)) return false;
    for (size_t i = 0; i < count; i++) {
      if (i > 0 && !put(",", 1)) return false;
      if (!writeString(keys[i]) || !put(":", 1)) return false;
      if (!write(object[keys[i]], skipSignature)) return false;
    }
    return put("}", 1);
  }

  bool writeArray(JsonArrayConst array, bool skipSignature) {
    if (!put("[", 1)) return false;
    bool first = true;
    for (JsonVariantConst item : array) {
      if (!first && !put(",", 1)) return false;
      first = false;
      if (!write(item, skipSignature)) return false;
    }
    return put("]", 1);
  }

  static int compareKeys(const void* left, const void* right) {
    const char* a = *(const char* const*)left;
    const char* b = *(const char* const*)right;
    return strcmp(a, b);
  }
};

}  // namespace

bool canonicalJson(JsonVariantConst value, bool skipSignature, char* out, size_t outCapacity, size_t* outLen) {
  if (out == nullptr || outCapacity == 0) return false;
  out[0] = 0;
  CanonicalWriter writer(out, outCapacity);
  if (!writer.write(value, skipSignature)) return false;
  if (outLen != nullptr) *outLen = writer.length();
  return true;
}
