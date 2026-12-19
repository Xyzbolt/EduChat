import 'dart:convert';

/// Canonical JSON encoder/decoder matching build/packets.md.
///
/// - object keys are sorted recursively
/// - the only escaped characters are " \ and control characters U+0000..U+001F
/// - no spaces are added
/// - JSON numbers with '.' or exponent markers are rejected
class CanonicalJson {
  static String encode(Object? value) {
    final buffer = StringBuffer();
    _write(value, buffer);
    return buffer.toString();
  }

  static List<int> encodeBytes(Object? value) => utf8.encode(encode(value));

  static Object? decode(String text) => _Parser(text).parse();

  static Object? decodeBytes(List<int> bytes) => decode(utf8.decode(bytes));

  static void _write(Object? value, StringBuffer out) {
    if (value == null) {
      out.write('null');
      return;
    }
    if (value is bool) {
      out.write(value ? 'true' : 'false');
      return;
    }
    if (value is int) {
      out.write(value.toString());
      return;
    }
    if (value is num) {
      if (value is double && !value.isFinite) {
        throw const FormatException('non-finite numbers are not allowed');
      }
      // Reject non-integer numeric forms by round-tripping through int.
      if (value is double) {
        if (value.truncateToDouble() != value) {
          throw const FormatException('floating point numbers are not allowed');
        }
        out.write(value.toInt().toString());
        return;
      }
      out.write(value.toString());
      return;
    }
    if (value is String) {
      _writeString(value, out);
      return;
    }
    if (value is List) {
      out.write('[');
      for (var i = 0; i < value.length; i++) {
        if (i > 0) out.write(',');
        _write(value[i], out);
      }
      out.write(']');
      return;
    }
    if (value is Map) {
      final keys = value.keys.map((k) => k.toString()).toList()..sort();
      // Detect duplicate keys after string conversion.
      for (var i = 1; i < keys.length; i++) {
        if (keys[i] == keys[i - 1]) {
          throw FormatException('duplicate key: ${keys[i]}');
        }
      }
      out.write('{');
      for (var i = 0; i < keys.length; i++) {
        if (i > 0) out.write(',');
        final key = keys[i];
        _writeString(key, out);
        out.write(':');
        _write(value[key], out);
      }
      out.write('}');
      return;
    }
    throw FormatException('unsupported type: ${value.runtimeType}');
  }

  static void _writeString(String value, StringBuffer out) {
    out.write('"');
    for (final rune in value.runes) {
      switch (rune) {
        case 0x22: // "
          out.write(r'\"');
        case 0x5c: // \
          out.write(r'\\');
        case 0x08:
          out.write(r'\b');
        case 0x09:
          out.write(r'\t');
        case 0x0a:
          out.write(r'\n');
        case 0x0c:
          out.write(r'\f');
        case 0x0d:
          out.write(r'\r');
        default:
          if (rune < 0x20) {
            out.write('\\u${rune.toRadixString(16).padLeft(4, '0')}');
          } else {
            out.writeCharCode(rune);
          }
      }
    }
    out.write('"');
  }
}

class _Parser {
  final String _text;
  int _i = 0;

  _Parser(this._text);

  Object? parse() {
    _skipWs();
    final value = _readValue();
    _skipWs();
    if (_i != _text.length) {
      throw const FormatException('trailing data after JSON value');
    }
    return value;
  }

  void _skipWs() {
    while (_i < _text.length) {
      final c = _text.codeUnitAt(_i);
      if (c == 0x20 || c == 0x09 || c == 0x0a || c == 0x0d) {
        _i++;
      } else {
        break;
      }
    }
  }

  Object? _readValue() {
    if (_i >= _text.length) throw const FormatException('unexpected end of JSON');
    final c = _text[_i];
    if (c == '{') return _readObject();
    if (c == '[') return _readArray();
    if (c == '"') return _readString();
    if (c == 't') return _readLiteral('true', true);
    if (c == 'f') return _readLiteral('false', false);
    if (c == 'n') return _readLiteral('null', null);
    if (c == '-' || (c.codeUnitAt(0) >= 0x30 && c.codeUnitAt(0) <= 0x39)) {
      return _readNumber();
    }
    throw FormatException('unexpected character: $c');
  }

  Object? _readLiteral(String literal, Object? value) {
    if (_text.startsWith(literal, _i)) {
      _i += literal.length;
      return value;
    }
    throw FormatException('invalid literal at $_i');
  }

  String _readString() {
    if (_text[_i] != '"') throw const FormatException('expected string');
    _i++;
    final buffer = StringBuffer();
    while (_i < _text.length) {
      final c = _text[_i];
      if (c == '"') {
        _i++;
        return buffer.toString();
      }
      if (c == r'\') {
        _i++;
        if (_i >= _text.length) throw const FormatException('bad escape');
        final e = _text[_i++];
        switch (e) {
          case '"':
            buffer.write('"');
          case r'\':
            buffer.write(r'\');
          case '/':
            buffer.write('/');
          case 'b':
            buffer.write('\b');
          case 'f':
            buffer.write('\f');
          case 'n':
            buffer.write('\n');
          case 'r':
            buffer.write('\r');
          case 't':
            buffer.write('\t');
          case 'u':
            if (_i + 4 > _text.length) {
              throw const FormatException('bad unicode escape');
            }
            final hex = _text.substring(_i, _i + 4);
            final code = int.tryParse(hex, radix: 16);
            if (code == null) throw const FormatException('bad unicode escape');
            buffer.writeCharCode(code);
            _i += 4;
          default:
            throw FormatException('bad escape: \\$e');
        }
      } else {
        final code = c.codeUnitAt(0);
        if (code < 0x20) {
          throw const FormatException('unescaped control character in string');
        }
        buffer.write(c);
        _i++;
      }
    }
    throw const FormatException('unterminated string');
  }

  num _readNumber() {
    final start = _i;
    if (_text[_i] == '-') _i++;
    if (_i >= _text.length) throw const FormatException('bad number');
    if (_text[_i] == '0') {
      _i++;
    } else if (_isDigit(_text[_i])) {
      while (_i < _text.length && _isDigit(_text[_i])) {
        _i++;
      }
    } else {
      throw const FormatException('bad number');
    }
    if (_i < _text.length && (_text[_i] == '.' || _text[_i] == 'e' || _text[_i] == 'E')) {
      throw const FormatException('floating point numbers are not allowed');
    }
    final raw = _text.substring(start, _i);
    final value = int.tryParse(raw);
    if (value == null) throw FormatException('bad integer: $raw');
    return value;
  }

  List<Object?> _readArray() {
    _i++; // [
    final list = <Object?>[];
    _skipWs();
    if (_i < _text.length && _text[_i] == ']') {
      _i++;
      return list;
    }
    while (true) {
      _skipWs();
      list.add(_readValue());
      _skipWs();
      if (_i >= _text.length) throw const FormatException('unterminated array');
      final c = _text[_i++];
      if (c == ']') return list;
      if (c != ',') throw const FormatException('expected , or ]');
    }
  }

  Map<String, Object?> _readObject() {
    _i++; // {
    final map = <String, Object?>{};
    _skipWs();
    if (_i < _text.length && _text[_i] == '}') {
      _i++;
      return map;
    }
    while (true) {
      _skipWs();
      if (_i >= _text.length || _text[_i] != '"') {
        throw const FormatException('expected string key');
      }
      final key = _readString();
      if (map.containsKey(key)) {
        throw FormatException('duplicate key: $key');
      }
      _skipWs();
      if (_i >= _text.length || _text[_i++] != ':') {
        throw const FormatException('expected :');
      }
      _skipWs();
      map[key] = _readValue();
      _skipWs();
      if (_i >= _text.length) throw const FormatException('unterminated object');
      final c = _text[_i++];
      if (c == '}') return map;
      if (c != ',') throw const FormatException('expected , or }');
    }
  }

  bool _isDigit(String c) {
    final code = c.codeUnitAt(0);
    return code >= 0x30 && code <= 0x39;
  }
}
