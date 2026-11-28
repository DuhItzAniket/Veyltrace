"""Ed25519 signatures (RFC 8032 §5.1) in pure Python, for minisign receipt signatures (10 §3.8).

Why pure Python: receipt signing is an optional, off-by-default demo feature, and a compiled
crypto dependency would enter `uv.lock` and the desktop bundle for it (ADR
20261129-ak-receipt-signing). The arithmetic follows the RFC 8032 §6 reference code: extended
twisted-Edwards coordinates, SHA-512 from hashlib, cofactorless verification. It is checked against
the RFC 8032 §7.1 test vectors (tests/test_signing.py).

It is not constant time, so a process that can time many signatures on the same machine could
learn about the secret key. That is acceptable for its one use, a person signing their own receipts
on their own laptop; never use it as a general-purpose signer. Verification also does not reject
small-order public keys, so keep it out of any multi-user path (the gateway never signs or verifies).
"""

from __future__ import annotations

import hashlib
from typing import Final

__all__ = ["PUBLIC_KEY_BYTES", "SEED_BYTES", "SIGNATURE_BYTES", "public_key", "sign", "verify"]

SEED_BYTES: Final = 32
PUBLIC_KEY_BYTES: Final = 32
SIGNATURE_BYTES: Final = 64

_P: Final = 2**255 - 19  # field prime
_L: Final = 2**252 + 27742317777372353535851937790883648493  # group order
_D: Final = -121665 * pow(121666, _P - 2, _P) % _P  # curve constant d
_SQRT_M1: Final = pow(2, (_P - 1) // 4, _P)

type _Point = tuple[int, int, int, int]  # extended coordinates (X, Y, Z, T), x = X/Z, y = Y/Z
_IDENTITY: Final[_Point] = (0, 1, 1, 0)


def _add(p: _Point, q: _Point) -> _Point:
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _mul(scalar: int, point: _Point) -> _Point:
    out = _IDENTITY
    while scalar > 0:
        if scalar & 1:
            out = _add(out, point)
        point = _add(point, point)
        scalar >>= 1
    return out


def _equal(p: _Point, q: _Point) -> bool:
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P != 0:
        return None
    return _P - x if (x & 1) != sign else x


_GY: Final = 4 * pow(5, _P - 2, _P) % _P
_GX: Final = _recover_x(_GY, 0) or 0
_G: Final[_Point] = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(point: _Point) -> bytes:
    z_inv = pow(point[2], _P - 2, _P)
    x, y = point[0] * z_inv % _P, point[1] * z_inv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(data: bytes) -> _Point | None:
    if len(data) != PUBLIC_KEY_BYTES:
        return None
    y = int.from_bytes(data, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _hash_int(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little")


def _expand(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != SEED_BYTES:
        msg = f"an Ed25519 seed has {SEED_BYTES} bytes, got {len(seed)}"
        raise ValueError(msg)
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return scalar, digest[32:]


def public_key(seed: bytes) -> bytes:
    """The 32-byte public key of a 32-byte secret seed."""
    scalar, _ = _expand(seed)
    return _compress(_mul(scalar, _G))


def sign(seed: bytes, message: bytes) -> bytes:
    """The 64-byte deterministic signature of `message` (RFC 8032 §5.1.6)."""
    scalar, prefix = _expand(seed)
    public = _compress(_mul(scalar, _G))
    r = _hash_int(prefix, message) % _L
    big_r = _compress(_mul(r, _G))
    h = _hash_int(big_r, public, message) % _L
    return big_r + int.to_bytes((r + h * scalar) % _L, 32, "little")


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    """True when `signature` is a valid signature of `message` under `public` (RFC 8032 §5.1.7)."""
    if len(signature) != SIGNATURE_BYTES:
        return False
    point_a = _decompress(public)
    point_r = _decompress(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if point_a is None or point_r is None or s >= _L:
        return False
    h = _hash_int(signature[:32], public, message) % _L
    return _equal(_mul(s, _G), _add(point_r, _mul(h, point_a)))
