#pragma once

#include <Arduino.h>

#ifndef ARDUINOJSON_USE_LONG_LONG
#define ARDUINOJSON_USE_LONG_LONG 1
#endif
#include <ArduinoJson.h>

String b64Encode(const uint8_t* data, size_t len);
bool b64Decode(const String& input, uint8_t* out, size_t outCapacity, size_t* outLen);
String uuidV4();

// Serializes a JsonVariant as canonical JSON for signature verification.
// Returns false when the value contains floats or more than 32 object keys.
bool canonicalJson(JsonVariantConst value, bool skipSignature, char* out, size_t outCapacity, size_t* outLen);
