"""The gateway's TLS certificate and its fingerprint (06 §3.6; ADR 20261204-ak-connections-and-security).

Why self-signed and pinned: plain HTTP binds loopback only, and a person running Veyltrace at home or
on a small server has no public name to get a certificate for. So a non-loopback listener without
`api.tls_cert` gets a self-signed certificate, generated once and kept under
`${VEYLTRACE_DATA}/gateway/tls/`. Clients do not check it against a CA: the pairing QR code carries the
certificate's SHA-256 (the *fingerprint*), and the phone app accepts exactly that certificate.

- EC P-256 key and an X.509 v3 certificate valid `VALID_DAYS`. Pinning ignores the validity period;
  browsers that are shown the certificate warn anyway, and the person compares the fingerprint.
- Subject alternative names: `localhost`, this machine's host name (IDNA-encoded; skipped when it is
  not a DNS name, `dns_name`), `127.0.0.1` and the LAN address,
  so a browser shows the usual "not trusted" warning rather than a name mismatch.
- The key file is created owner-only where the OS has mode bits; on Windows the data root is per user.
- To rotate, delete both files: the next start makes a new pair, and every device must pair again.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import os
import re
import secrets
import socket
from pathlib import Path
from typing import Final

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from veyltrace_core.config import data_root
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.filelock import FileLock

__all__ = [
    "TLS_DIR",
    "VALID_DAYS",
    "auto_tls_paths",
    "dns_name",
    "ensure_certificate",
    "fingerprint",
    "fingerprint_of",
    "format_fingerprint",
]

#: Where generated files live, relative to the data root.
TLS_DIR: Final = ("gateway", "tls")
_CERT, _KEY = "cert.pem", "key.pem"
#: Five years (a priori): long enough never to surprise a person; pinning ignores it anyway.
VALID_DAYS: Final = 5 * 365
_KEY_MODE: Final = 0o600
_GROUP: Final = 4
#: One DNS label (RFC 1123): 1-63 letters, digits or hyphens, not starting or ending with a hyphen.
_LABEL_RE: Final = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
#: Longest DNS name in text form (RFC 1035 §2.3.4).
_DNS_MAX: Final = 253


def auto_tls_paths(root: Path | None = None) -> tuple[Path, Path]:
    """`(cert.pem, key.pem)` under `<data root>/gateway/tls/`."""
    base = (root if root is not None else data_root()).joinpath(*TLS_DIR)
    return base / _CERT, base / _KEY


def dns_name(host: str) -> str | None:
    """`host` as an ASCII DNS name for a certificate, or None when it cannot be one. A Unicode
    name (Windows allows `Büro-PC`) is IDNA-encoded; one that does not encode, or is not letters,
    digits and hyphens in dot-separated labels, is skipped: pinning never reads the SAN, and a
    computer name must not stop the certificate from being made (#685 review)."""
    try:
        encoded = host.strip().lower().encode("idna").decode("ascii")
    except UnicodeError:
        return None
    if len(encoded) > _DNS_MAX or not all(_LABEL_RE.fullmatch(label) for label in encoded.split(".")):
        return None
    return encoded


def _names(extra_ips: tuple[str, ...]) -> list[x509.GeneralName]:
    names: list[x509.GeneralName] = [x509.DNSName("localhost")]
    host = dns_name(socket.gethostname())
    if host is not None and host != "localhost":
        names.append(x509.DNSName(host))
    seen: set[str] = set()
    for raw in ("127.0.0.1", *extra_ips):
        try:
            address = ipaddress.ip_address(raw.strip("[]"))
        except ValueError:
            continue
        if str(address) not in seen and not address.is_unspecified:
            seen.add(str(address))
            names.append(x509.IPAddress(address))
    return names


def _write(path: Path, data: bytes, mode: int | None) -> None:
    """Write through a fresh, randomly named temporary file (`O_EXCL`: a leftover file with wider
    permissions is never reused), then rename it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, mode if mode is not None else 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def ensure_certificate(
    root: Path | None = None, *, extra_ips: tuple[str, ...] = (), now: dt.datetime | None = None
) -> tuple[Path, Path, bool]:
    """The generated `(cert, key)` paths, making them first when either is missing.

    Returns `created` as the third item, so the caller can say that devices must pair again. A
    half-written pair (one file only) is replaced as a whole.
    """
    cert_path, key_path = auto_tls_paths(root)
    if cert_path.is_file() and key_path.is_file():
        return cert_path, key_path, False
    # `pair` and the gateway may both make the first certificate: one lock, checked again inside,
    # so the two never end up with a certificate and a key from different runs.
    with FileLock(cert_path.with_name("tls.lock")):
        if cert_path.is_file() and key_path.is_file():
            return cert_path, key_path, False
        return _generate(cert_path, key_path, extra_ips, now)


def _generate(
    cert_path: Path, key_path: Path, extra_ips: tuple[str, ...], now: dt.datetime | None
) -> tuple[Path, Path, bool]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Veyltrace gateway")])
    start = (now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=1)  # tolerate a slow phone clock
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + dt.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(_names(extra_ips)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    _write(key_path, key_pem, _KEY_MODE)
    _write(cert_path, cert.public_bytes(serialization.Encoding.PEM), None)
    return cert_path, key_path, True


def fingerprint_of(der: bytes) -> str:
    """64 lower-case hex digits: SHA-256 of a certificate's DER bytes (what the phone pins)."""
    return hashlib.sha256(der).hexdigest()


def fingerprint(cert_path: Path) -> str:
    """The fingerprint of the first certificate in a PEM file; a file that is not one is exit 4."""
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read the TLS certificate {cert_path}: {exc}") from exc
    return fingerprint_of(cert.public_bytes(serialization.Encoding.DER))


def format_fingerprint(value: str) -> str:
    """`ab12cd34…` -> `AB12 CD34 …`: 16 groups of 4, for a person to compare by eye."""
    upper = value.upper()
    return " ".join(upper[i : i + _GROUP] for i in range(0, len(upper), _GROUP))
