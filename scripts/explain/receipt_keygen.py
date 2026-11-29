"""Create a minisign key pair for optional receipt signing (10 §3.8 step 6; ADR 20261129-ak-receipt-signing).

Usage: `uv run python scripts/explain/receipt_keygen.py <dir> [--name veyltrace]`

Writes `<dir>/<name>.key` (unencrypted secret key, as `minisign -G -W` would) and `<dir>/<name>.pub`
(public key). Then:

- signing: set `causivra.signing.enabled: true` (or `--set causivra.signing.enabled=true`) and
  `VEYLTRACE_MINISIGN_SECRET_KEY=<dir>/<name>.key`; step 10b writes `receipt.json.minisig`;
- verifying: `veyltrace replay <receipt.json> --public-key <dir>/<name>.pub`, or set
  `causivra.signing.public_key_path`; `minisign -Vm receipt.json -p <dir>/<name>.pub` works too.

Keep the secret key outside the repository and outside any run directory; the public key may be
committed. Refuses to overwrite an existing file. Exit 0 written, 2 refused.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

from veyltrace_causivra.signing import SecretKey


def _write_new(path: Path, text: str, *, private: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o600 if private else 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(text.encode("ascii"))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("directory", type=Path)
    ap.add_argument("--name", default="veyltrace", help="file stem of the key pair (default: veyltrace)")
    args = ap.parse_args(argv)
    directory: Path = args.directory
    secret_path, public_path = directory / f"{args.name}.key", directory / f"{args.name}.pub"
    if existing := [p for p in (secret_path, public_path) if p.exists()]:
        print(f"receipt_keygen: refusing to overwrite {', '.join(map(str, existing))}", file=sys.stderr)
        return 2
    directory.mkdir(parents=True, exist_ok=True)
    key = SecretKey.from_seed(secrets.token_bytes(32), secrets.token_bytes(8))
    _write_new(secret_path, key.to_text(), private=True)
    _write_new(public_path, key.public_key().to_text(), private=False)
    print(f"key id {key.key_id_hex}\nsecret key: {secret_path}\npublic key: {public_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
