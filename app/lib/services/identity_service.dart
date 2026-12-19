import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:cryptography/cryptography.dart';
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import 'canonical_json.dart';
import 'constants.dart' as c;

class Identity {
  final SimpleKeyPairData signing;
  final SimpleKeyPairData encryption;
  final String publicId;
  int seq;
  String displayName;
  String bio;

  Identity({
    required this.signing,
    required this.encryption,
    required this.publicId,
    required this.seq,
    required this.displayName,
    required this.bio,
  });

  Map<String, Object?> toJson() => {
        'version': c.wireVersion,
        'publicId': publicId,
        'signingPrivateKey': base64Encode(signing.bytes),
        'signingPublicKey': base64Encode(signing.publicKey.bytes),
        'encryptionPrivateKey': base64Encode(encryption.bytes),
        'encryptionPublicKey': base64Encode(encryption.publicKey.bytes),
        'seq': seq,
        'displayName': displayName,
        'bio': bio,
      };

  static Identity fromJson(Map<String, Object?> json) {
    final seq = json['seq'];
    if (seq is! int || seq < 1) {
      throw const FormatException('identity seq must be >= 1');
    }
    final name = json['displayName'];
    if (name is! String || name.isEmpty || utf8.encode(name).length > c.displayNameMax) {
      throw const FormatException('invalid display name');
    }
    return Identity(
      publicId: json['publicId'] as String,
      signing: SimpleKeyPairData(
        base64Decode(json['signingPrivateKey'] as String),
        publicKey: SimplePublicKey(
          base64Decode(json['signingPublicKey'] as String),
          type: KeyPairType.ed25519,
        ),
        type: KeyPairType.ed25519,
      ),
      encryption: SimpleKeyPairData(
        base64Decode(json['encryptionPrivateKey'] as String),
        publicKey: SimplePublicKey(
          base64Decode(json['encryptionPublicKey'] as String),
          type: KeyPairType.x25519,
        ),
        type: KeyPairType.x25519,
      ),
      seq: seq,
      displayName: name,
      bio: (json['bio'] as String?) ?? '',
    );
  }
}

class IdentityService {
  final Ed25519 ed25519 = Ed25519();
  final X25519 x25519 = X25519();

  Future<File> _file() async {
    final dir = await getApplicationSupportDirectory();
    await dir.create(recursive: true);
    return File(p.join(dir.path, 'identity.json'));
  }

  Future<Identity?> load() async {
    final file = await _file();
    if (!await file.exists()) return null;
    try {
      final json = CanonicalJson.decode(await file.readAsString());
      if (json is! Map<String, Object?>) return null;
      return Identity.fromJson(json);
    } catch (_) {
      return null;
    }
  }

  Future<void> save(Identity identity) async {
    final file = await _file();
    final tmp = File('${file.path}.tmp');
    await tmp.writeAsString(CanonicalJson.encode(identity.toJson()), flush: true);
    await tmp.rename(file.path);
  }

  Future<Identity> create(String displayName, {String bio = ''}) async {
    final nameBytes = utf8.encode(displayName);
    if (displayName.isEmpty || nameBytes.length > c.displayNameMax) {
      throw const FormatException('display name must be 1-32 UTF-8 bytes');
    }
    final bioBytes = utf8.encode(bio);
    if (bioBytes.length > c.bioMax) {
      throw const FormatException('bio is too long');
    }
    final signing = await ed25519.newKeyPair();
    final signingData = await signing.extract();
    final encryption = await x25519.newKeyPair();
    final encData = await encryption.extract();
    final identity = Identity(
      signing: SimpleKeyPairData(
        signingData.bytes,
        publicKey: SimplePublicKey((await signing.extractPublicKey()).bytes, type: KeyPairType.ed25519),
        type: KeyPairType.ed25519,
      ),
      encryption: SimpleKeyPairData(
        encData.bytes,
        publicKey: SimplePublicKey((await encryption.extractPublicKey()).bytes, type: KeyPairType.x25519),
        type: KeyPairType.x25519,
      ),
      publicId: base64Encode((await signing.extractPublicKey()).bytes),
      seq: 1,
      displayName: displayName,
      bio: bio,
    );
    await save(identity);
    return identity;
  }

  Future<int> nextSeq(Identity identity) async {
    final value = identity.seq;
    identity.seq += 1;
    await save(identity);
    return value;
  }
}

String randomId() {
  final r = Random.secure();
  final bytes = List<int>.generate(16, (_) => r.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  String hex(int n) => n.toRadixString(16).padLeft(2, '0');
  final b = bytes.map(hex).toList();
  return '${b[0]}${b[1]}${b[2]}${b[3]}-${b[4]}${b[5]}-${b[6]}${b[7]}-${b[8]}${b[9]}-${b[10]}${b[11]}${b[12]}${b[13]}${b[14]}${b[15]}';
}
