"""Optional receipt signing in the minisign format (10 §3.8 step 6, R2 of §3.9).

Why: a receipt proves *what* produced a verdict; a signature adds *who* vouches for it. minisign's
format is small, documented and has a standalone verifier, so a third party can check a receipt
with `minisign -Vm receipt.json -p veyltrace.pub` without installing Veyltrace (ADR
20261129-ak-receipt-signing).

Formats (minisign 0.11):

- public key: `untrusted comment: …` line, then base64 of `"Ed" ‖ key_id[8] ‖ public_key[32]`;
- secret key: `untrusted comment: …` line, then base64 of `"Ed" ‖ kdf_alg[2] ‖ "B2" ‖ salt[32] ‖
  opslimit[8] ‖ memlimit[8] ‖ key_id[8] ‖ secret_key[64] ‖ checksum[32]`, where the checksum is
  BLAKE2b-256 of `"Ed" ‖ key_id ‖ secret_key`. Only unencrypted keys (`kdf_alg` = two zero bytes,
  `minisign -G -W`) are read: a password prompt has no place in a pipeline step;
- signature: `untrusted comment: …`, base64 of `alg[2] ‖ key_id[8] ‖ signature[64]`,
  `trusted comment: …`, base64 of the global signature over `signature ‖ trusted comment`. `alg`
  "ED" signs the BLAKE2b-512 digest of the file (minisign's default), "Ed" the file itself; both
  verify, signing writes "ED".

The trusted comment carries no timestamp, so signing the same receipt with the same key gives the
same bytes. The `.minisig` file is outside every hash, and nothing here reads the clock.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from veyltrace_causivra import ed25519
from veyltrace_core import textio

__all__ = [
    "SECRET_KEY_ENV",
    "SIGNATURE_SUFFIX",
    "PublicKey",
    "SecretKey",
    "SigningError",
    "load_public_key",
    "load_secret_key",
    "sign",
    "verify",
]

#: Environment variable naming the secret-key file (never a repository path; packages/causivra/AGENTS.md).
SECRET_KEY_ENV: Final = "VEYLTRACE_MINISIGN_SECRET_KEY"
#: The signature file sits next to the signed file: `receipt.json.minisig`.
SIGNATURE_SUFFIX: Final = ".minisig"

_ALG: Final = b"Ed"  # Ed25519 over the message itself (legacy minisign)
_ALG_HASHED: Final = b"ED"  # Ed25519 over BLAKE2b-512(message)
_KDF_NONE: Final = b"\x00\x00"
_KDF_SCRYPT: Final = b"Sc"
_CHK_ALG: Final = b"B2"
_KEY_ID_BYTES: Final = 8
_UNTRUSTED: Final = "untrusted comment: "
_TRUSTED: Final = "trusted comment: "
_PUBLIC_LEN: Final = 2 + _KEY_ID_BYTES + ed25519.PUBLIC_KEY_BYTES
_SECRET_LEN: Final = 2 + 2 + 2 + 32 + 8 + 8 + _KEY_ID_BYTES + 64 + 32
_SIG_LEN: Final = 2 + _KEY_ID_BYTES + ed25519.SIGNATURE_BYTES


class SigningError(ValueError):
    """A key or signature file is malformed, or a signature does not verify."""


def _key_id_hex(key_id: bytes) -> str:
    """minisign prints the key id as the little-endian 64-bit integer in upper-case hex."""
    return f"{int.from_bytes(key_id, 'little'):016X}"


def _lines(text: str, what: str, count: int) -> list[str]:
    lines = [line.rstrip("\r") for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) != count:
        msg = f"{what}: expected {count} lines, got {len(lines)}"
        raise SigningError(msg)
    if not lines[0].startswith(_UNTRUSTED):
        msg = f"{what}: the first line must start with {_UNTRUSTED!r}"
        raise SigningError(msg)
    return lines


def _b64(line: str, length: int, what: str) -> bytes:
    try:
        data = base64.b64decode(line.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        msg = f"{what}: not base64 ({exc})"
        raise SigningError(msg) from exc
    if len(data) != length:
        msg = f"{what}: {len(data)} bytes, expected {length}"
        raise SigningError(msg)
    return data


@dataclass(frozen=True)
class PublicKey:
    """A minisign public key: its 8-byte id and the 32-byte Ed25519 key."""

    key_id: bytes
    key: bytes

    @property
    def key_id_hex(self) -> str:
        return _key_id_hex(self.key_id)

    @classmethod
    def from_text(cls, text: str) -> PublicKey:
        lines = _lines(text, "public key", 2)
        data = _b64(lines[1], _PUBLIC_LEN, "public key")
        if data[:2] != _ALG:
            msg = f"public key: algorithm {data[:2]!r}, expected {_ALG!r}"
            raise SigningError(msg)
        return cls(key_id=data[2:10], key=data[10:])

    def to_text(self) -> str:
        body = base64.b64encode(_ALG + self.key_id + self.key).decode("ascii")
        return f"{_UNTRUSTED}minisign public key {self.key_id_hex}\n{body}\n"


@dataclass(frozen=True)
class SecretKey:
    """An unencrypted minisign secret key: its id and the 32-byte Ed25519 seed."""

    key_id: bytes
    seed: bytes

    def __repr__(self) -> str:  # never print key material
        return f"SecretKey(key_id={self.key_id_hex})"

    @property
    def key_id_hex(self) -> str:
        return _key_id_hex(self.key_id)

    def public_key(self) -> PublicKey:
        return PublicKey(key_id=self.key_id, key=ed25519.public_key(self.seed))

    @classmethod
    def from_seed(cls, seed: bytes, key_id: bytes) -> SecretKey:
        """A key from caller-supplied entropy (the keygen script; tests use fixed bytes)."""
        if len(seed) != ed25519.SEED_BYTES or len(key_id) != _KEY_ID_BYTES:
            msg = f"a key needs a {ed25519.SEED_BYTES}-byte seed and an {_KEY_ID_BYTES}-byte id"
            raise SigningError(msg)
        return cls(key_id=key_id, seed=seed)

    @classmethod
    def from_text(cls, text: str) -> SecretKey:
        lines = _lines(text, "secret key", 2)
        data = _b64(lines[1], _SECRET_LEN, "secret key")
        alg, kdf, chk_alg = data[0:2], data[2:4], data[4:6]
        if alg != _ALG or chk_alg != _CHK_ALG:
            msg = f"secret key: algorithms {alg!r}/{chk_alg!r}, expected {_ALG!r}/{_CHK_ALG!r}"
            raise SigningError(msg)
        if kdf == _KDF_SCRYPT:
            msg = (
                "secret key: password-protected minisign keys are not supported; create one without "
                "a password (`minisign -G -W`, or scripts/explain/receipt_keygen.py)"
            )
            raise SigningError(msg)
        if kdf != _KDF_NONE:
            msg = f"secret key: unknown key derivation {kdf!r}"
            raise SigningError(msg)
        key_id, secret, checksum = data[54:62], data[62:126], data[126:158]
        if hashlib.blake2b(alg + key_id + secret, digest_size=32).digest() != checksum:
            msg = "secret key: checksum mismatch (corrupted key file)"
            raise SigningError(msg)
        seed = secret[:32]
        if ed25519.public_key(seed) != secret[32:]:
            msg = "secret key: the embedded public key does not belong to the secret key"
            raise SigningError(msg)
        return cls(key_id=key_id, seed=seed)

    def to_text(self) -> str:
        secret = self.seed + ed25519.public_key(self.seed)
        checksum = hashlib.blake2b(_ALG + self.key_id + secret, digest_size=32).digest()
        data = _ALG + _KDF_NONE + _CHK_ALG + bytes(32 + 8 + 8) + self.key_id + secret + checksum
        return (
            f"{_UNTRUSTED}minisign secret key {self.key_id_hex}\n{base64.b64encode(data).decode('ascii')}\n"
        )


def load_public_key(path: Path) -> PublicKey:
    """Read a minisign public key file (OSError when unreadable, SigningError when malformed)."""
    return PublicKey.from_text(textio.read_text(path))


def load_secret_key(path: Path) -> SecretKey:
    """Read an unencrypted minisign secret key file."""
    return SecretKey.from_text(textio.read_text(path))


def _check_comment(comment: str, what: str) -> None:
    if "\n" in comment or "\r" in comment:
        msg = f"{what} must be one line"
        raise SigningError(msg)


def sign(data: bytes, key: SecretKey, *, trusted_comment: str, untrusted_comment: str) -> str:
    """The `.minisig` text for `data`: prehashed ("ED") signature plus the global signature."""
    _check_comment(trusted_comment, "trusted comment")
    _check_comment(untrusted_comment, "untrusted comment")
    signature = ed25519.sign(key.seed, hashlib.blake2b(data, digest_size=64).digest())
    comment = trusted_comment.encode("utf-8")
    global_signature = ed25519.sign(key.seed, signature + comment)
    first = base64.b64encode(_ALG_HASHED + key.key_id + signature).decode("ascii")
    second = base64.b64encode(global_signature).decode("ascii")
    return f"{_UNTRUSTED}{untrusted_comment}\n{first}\n{_TRUSTED}{trusted_comment}\n{second}\n"


def verify(data: bytes, signature_text: str, key: PublicKey) -> str:
    """Check a `.minisig` text against `data` and `key`; returns the trusted comment.

    Raises SigningError naming the first failed check: format, key id, signature, trusted comment.
    """
    lines = _lines(signature_text, "signature", 4)
    raw = _b64(lines[1], _SIG_LEN, "signature")
    alg, key_id, signature = raw[:2], raw[2:10], raw[10:]
    if alg not in (_ALG, _ALG_HASHED):
        msg = f"signature: algorithm {alg!r}, expected {_ALG_HASHED!r} or {_ALG!r}"
        raise SigningError(msg)
    if key_id != key.key_id:
        msg = f"signature: made with key {_key_id_hex(key_id)}, the public key is {key.key_id_hex}"
        raise SigningError(msg)
    message = hashlib.blake2b(data, digest_size=64).digest() if alg == _ALG_HASHED else data
    if not ed25519.verify(key.key, message, signature):
        msg = "signature: does not verify (the signed file changed, or another key signed it)"
        raise SigningError(msg)
    if not lines[2].startswith(_TRUSTED):
        msg = f"signature: the third line must start with {_TRUSTED!r}"
        raise SigningError(msg)
    comment = lines[2][len(_TRUSTED) :]
    global_signature = _b64(lines[3], ed25519.SIGNATURE_BYTES, "global signature")
    if not ed25519.verify(key.key, signature + comment.encode("utf-8"), global_signature):
        msg = "signature: the trusted comment does not verify"
        raise SigningError(msg)
    return comment
