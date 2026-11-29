"""Ed25519 and the minisign file formats behind optional receipt signing (10 §3.8 step 6)."""

from __future__ import annotations

import base64
import hashlib

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from veyltrace_causivra import ed25519
from veyltrace_causivra.signing import PublicKey, SecretKey, SigningError, sign, verify

# RFC 8032 §7.1, TEST 1-3: (secret seed, public key, message, signature), hex.
RFC8032 = (
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
)
SEED = bytes(range(32))
KEY_ID = bytes.fromhex("0123456789abcdef")
KEY = SecretKey.from_seed(SEED, KEY_ID)
DATA = b'{"_type":"https://in-toto.io/Statement/v1"}\n'
COMMENT = "file:receipt.json\thashed\trun_id:0123456789abcdef"


@pytest.mark.parametrize(("seed", "public", "message", "signature"), RFC8032)
def test_rfc8032_vectors(seed: str, public: str, message: str, signature: str) -> None:
    sk, pk, msg, sig = (bytes.fromhex(x) for x in (seed, public, message, signature))
    assert ed25519.public_key(sk) == pk
    assert ed25519.sign(sk, msg) == sig
    assert ed25519.verify(pk, msg, sig)
    assert not ed25519.verify(pk, msg + b"\x00", sig)
    assert not ed25519.verify(pk, msg, sig[:63] + bytes([sig[63] ^ 1]))


def test_verify_rejects_malformed_inputs() -> None:
    sk, pk, _, sig = (bytes.fromhex(x) for x in RFC8032[0])
    assert not ed25519.verify(pk, b"", sig[:32])  # short signature
    assert not ed25519.verify(pk[:31], b"", sig)  # short key
    order = 2**252 + 27742317777372353535851937790883648493
    s = int.from_bytes(sig[32:], "little") + order  # same point, non-canonical scalar
    assert not ed25519.verify(pk, b"", sig[:32] + (s % 2**256).to_bytes(32, "little"))
    with pytest.raises(ValueError, match="32 bytes"):
        ed25519.sign(sk[:16], b"")


@settings(max_examples=25, deadline=None)
@given(st.binary(max_size=200), st.binary(min_size=32, max_size=32))
def test_sign_then_verify(message: bytes, seed: bytes) -> None:
    signature = ed25519.sign(seed, message)
    assert ed25519.verify(ed25519.public_key(seed), message, signature)
    assert ed25519.sign(seed, message) == signature  # deterministic (RFC 8032 §5.1.6)


def test_key_files_round_trip() -> None:
    public = KEY.public_key()
    assert PublicKey.from_text(public.to_text()) == public
    assert SecretKey.from_text(KEY.to_text()) == KEY
    raw = base64.b64decode(public.to_text().splitlines()[1])
    assert raw == b"Ed" + KEY_ID + ed25519.public_key(SEED)  # minisign's public key layout
    assert SEED.hex() not in repr(KEY) and KEY.key_id_hex in repr(KEY)


def _secret_bytes(text: str) -> bytearray:
    return bytearray(base64.b64decode(text.splitlines()[1]))


def _secret_text(data: bytearray) -> str:
    return f"untrusted comment: x\n{base64.b64encode(bytes(data)).decode()}\n"


def test_secret_key_layout_and_checksum() -> None:
    data = _secret_bytes(KEY.to_text())
    assert len(data) == 158 and data[:6] == b"Ed\x00\x00B2"
    secret = SEED + ed25519.public_key(SEED)
    assert data[54:62] == KEY_ID and data[62:126] == secret
    assert data[126:] == hashlib.blake2b(b"Ed" + KEY_ID + secret, digest_size=32).digest()
    data[70] ^= 1
    with pytest.raises(SigningError, match="checksum"):
        SecretKey.from_text(_secret_text(data))


def test_password_protected_and_unknown_keys_are_refused() -> None:
    data = _secret_bytes(KEY.to_text())
    data[2:4] = b"Sc"
    with pytest.raises(SigningError, match="password-protected"):
        SecretKey.from_text(_secret_text(data))
    with pytest.raises(SigningError, match="2 lines"):
        SecretKey.from_text("untrusted comment: x\n")
    with pytest.raises(SigningError, match="base64"):
        PublicKey.from_text("untrusted comment: x\n!!!\n")
    with pytest.raises(SigningError, match="untrusted comment"):
        PublicKey.from_text("comment\nAAAA\n")


def test_signature_layout_is_minisign_prehashed() -> None:
    text = sign(DATA, KEY, trusted_comment=COMMENT, untrusted_comment="veyltrace receipt signature")
    lines = text.splitlines()
    assert lines[0] == "untrusted comment: veyltrace receipt signature"
    assert lines[2] == f"trusted comment: {COMMENT}"
    raw = base64.b64decode(lines[1])
    signature = ed25519.sign(SEED, hashlib.blake2b(DATA, digest_size=64).digest())
    assert raw == b"ED" + KEY_ID + signature
    assert base64.b64decode(lines[3]) == ed25519.sign(SEED, signature + COMMENT.encode())
    assert sign(DATA, KEY, trusted_comment=COMMENT, untrusted_comment="veyltrace receipt signature") == text
    assert verify(DATA, text, KEY.public_key()) == COMMENT


def test_legacy_unhashed_signatures_verify() -> None:
    signature = ed25519.sign(SEED, DATA)
    first = base64.b64encode(b"Ed" + KEY_ID + signature).decode()
    second = base64.b64encode(ed25519.sign(SEED, signature + b"legacy")).decode()
    text = f"untrusted comment: x\n{first}\ntrusted comment: legacy\n{second}\n"
    assert verify(DATA, text.replace("\n", "\r\n"), KEY.public_key()) == "legacy"


def test_bad_signatures_are_refused() -> None:
    text = sign(DATA, KEY, trusted_comment=COMMENT, untrusted_comment="u")
    public = KEY.public_key()
    with pytest.raises(SigningError, match="does not verify"):
        verify(DATA + b" ", text, public)
    with pytest.raises(SigningError, match="trusted comment does not verify"):
        verify(DATA, text.replace("run_id:0123", "run_id:9999"), public)
    other = SecretKey.from_seed(bytes(32), bytes(8)).public_key()
    with pytest.raises(SigningError, match="made with key"):
        verify(DATA, text, other)
    with pytest.raises(SigningError, match="does not verify"):
        verify(DATA, text, PublicKey(key_id=KEY_ID, key=other.key))
    with pytest.raises(SigningError, match="one line"):
        sign(DATA, KEY, trusted_comment="a\nb", untrusted_comment="u")
