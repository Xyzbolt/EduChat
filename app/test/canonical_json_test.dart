import 'package:flutter_test/flutter_test.dart';
import 'package:educhat/services/canonical_json.dart';

void main() {
  test('control characters use lowercase unicode escapes', () {
    final encoded = CanonicalJson.encode(<String, Object?>{
      'text': 'a\nb\t"c\\d',
    });
    expect(encoded, '{"text":"a\\u000ab\\u0009\\"c\\\\d"}');
  });

  test('keys are sorted and integers stay base 10', () {
    final encoded = CanonicalJson.encode(<String, Object?>{
      'b': 12,
      'a': 1733580000250,
    });
    expect(encoded, '{"a":1733580000250,"b":12}');
  });
}
