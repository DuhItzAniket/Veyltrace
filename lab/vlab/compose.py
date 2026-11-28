"""Pins, vendoring, up/down and capture for the `otel` profile (05 §4).

The OpenTelemetry Demo 3.1.0 runs on Docker Compose from files vendored at the pinned tag, with
the VeylLab overlay `lab/otel/compose.veyllab.yaml` on top. Every compose call names the project
(`-p`), the project directory and both files, so the lab never acts on another Compose project.
The Collector writes the same spool files as the `ob` profile (05 §3.3), to a host folder under
`lab/captures/`, so a capture has the same `otlp/{traces,metrics,logs}.jsonl` layout.
"""

from __future__ import annotations

import io
import shutil
import tarfile
import urllib.request
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from vlab import CAPTURES_DIR, LAB_DIR
from vlab.cluster import sha256_file
from vlab.shell import Runner

OTEL_DIR = LAB_DIR / "otel"
PINS_FILE = OTEL_DIR / "pins.yaml"
UPSTREAM_DIR = OTEL_DIR / "upstream"
SUMS_FILE = UPSTREAM_DIR / "SHA256SUMS"
OVERLAY_FILE = OTEL_DIR / "compose.veyllab.yaml"
ENV_FILE = OTEL_DIR / "veyllab.env"
#: Host folders the overlay mounts (git-ignored with the rest of lab/captures/).
RUN_DIR = CAPTURES_DIR / "otel"
SPOOL_DIR = RUN_DIR / "spool"
FLAGD_DIR = RUN_DIR / "flagd"
FLAGD_FILE = "demo.flagd.json"
#: Compose readiness wait in seconds; the first start pulls every image (a priori, as the ob
#: profile's 900 s app wait).
UP_TIMEOUT_S = 900


def load_pins(path: Path = PINS_FILE) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        pins: dict[str, Any] = yaml.safe_load(fh)
    return pins


def compose(pins: Mapping[str, Any], *args: str) -> list[str]:
    """A `docker compose` command for the demo project with the VeylLab overlay."""
    return [
        "docker", "compose",
        "--project-name", str(pins["project"]),
        "--project-directory", str(UPSTREAM_DIR),
        "--env-file", str(UPSTREAM_DIR / "demo.env"),
        "--env-file", str(ENV_FILE),
        "-f", str(UPSTREAM_DIR / "compose.yaml"),
        "-f", str(OVERLAY_FILE),
        *args,
    ]  # fmt: skip


def vendored_files(pins: Mapping[str, Any]) -> dict[str, str]:
    """{path in the archive: path under upstream/}; `rename` keeps a file out of an ignore rule
    (the demo's `.env` is vendored as `demo.env`: AGENTS.md §4.6 never commits a `.env`)."""
    rename: dict[str, str] = {str(k): str(v) for k, v in pins["demo"].get("rename", {}).items()}
    return {str(f): rename.get(str(f), str(f)) for f in pins["demo"]["files"]}


def vendor_problem(pins: Mapping[str, Any]) -> str | None:
    """Why the vendored demo files cannot be used, or None if each matches SHA256SUMS."""
    if not SUMS_FILE.is_file():
        return "lab/otel/upstream is not vendored yet: run `lab/up.py --vendor --profile otel`"
    expected = dict(
        (name, digest)
        for digest, name in (
            line.split(None, 1) for line in SUMS_FILE.read_text(encoding="utf-8").splitlines()
        )
    )
    for name in vendored_files(pins).values():
        path = UPSTREAM_DIR / name
        if not path.is_file():
            return f"lab/otel/upstream/{name} is missing: run `lab/up.py --vendor --profile otel`"
        if expected.get(name) != (actual := sha256_file(path)):
            return f"lab/otel/upstream/{name} hash {actual} does not match SHA256SUMS {expected.get(name)}"
    return None


def extract_vendored(archive: bytes, pins: Mapping[str, Any], target: Path = UPSTREAM_DIR) -> dict[str, str]:
    """Write the pinned files of the tag archive under ``target``; return {name: sha256}.

    The archive must carry the pinned commit in its git-archive pax comment, so a moved tag is
    refused instead of vendored. Only the listed files are read; nothing in the archive runs.
    """
    commit = str(pins["demo"]["commit"])
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        found = tar.pax_headers.get("comment")
        if found != commit:
            raise ValueError(f"archive is commit {found!r}, pins.yaml expects {commit}")
        root = tar.getnames()[0].split("/", 1)[0]
        sums: dict[str, str] = {}
        for name, local in vendored_files(pins).items():
            rel = PurePosixPath(local)
            if any(PurePosixPath(n).is_absolute() or ".." in PurePosixPath(n).parts for n in (name, local)):
                raise ValueError(f"vendored file {name!r} must be a relative path inside the archive")
            member = tar.getmember(f"{root}/{name}")
            if not member.isfile():
                raise ValueError(f"{name} is not a regular file in the archive")
            fh = tar.extractfile(member)
            assert fh is not None  # a regular file always has a body
            body = fh.read()
            out = target.joinpath(*rel.parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(body)
            sums[local] = sha256_file(out)
    lines = "".join(f"{digest}  {name}\n" for name, digest in sorted(sums.items()))
    (target / "SHA256SUMS").write_bytes(lines.encode("utf-8"))
    return sums


def vendor(pins: Mapping[str, Any]) -> int:
    """Download the pinned tag archive and vendor the files the overlay needs (05 §4)."""
    url = str(pins["demo"]["archive_url"])
    with urllib.request.urlopen(url, timeout=120) as resp:
        archive: bytes = resp.read()
    sums = extract_vendored(archive, pins)
    for name, digest in sorted(sums.items()):
        print(f"vendored lab/otel/upstream/{name} sha256={digest}")
    return 0


def kind_node_exists(runner: Runner, node_container: str) -> bool:
    """True if the `ob` profile's kind node container exists (needs only docker, not kind)."""
    out = runner.run(
        ["docker", "ps", "--all", "--filter", f"name=^/{node_container}$", "--format", "{{.Names}}"]
    )
    return node_container in out.split()


def prepare_run_dir(runner: Runner) -> None:
    """Create the spool and a fresh writable flag file from the vendored defaults.

    flagd and its UI mount this copy, not the vendored file, so flag flips never touch git, and
    every `up` starts with every flag at its upstream default.
    """
    runner.step(f"mkdir {SPOOL_DIR} {FLAGD_DIR}; copy upstream/src/flagd/{FLAGD_FILE}")
    if runner.dry_run:
        return
    SPOOL_DIR.mkdir(parents=True, exist_ok=True)
    FLAGD_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(UPSTREAM_DIR / "src" / "flagd" / FLAGD_FILE, FLAGD_DIR / FLAGD_FILE)


def up(runner: Runner, pins: Mapping[str, Any]) -> None:
    prepare_run_dir(runner)
    runner.run(
        compose(
            pins,
            "up",
            "--detach",
            "--no-build",
            "--remove-orphans",
            "--wait",
            "--wait-timeout",
            str(UP_TIMEOUT_S),
        )
    )


def down(runner: Runner, pins: Mapping[str, Any]) -> None:
    """Stop and remove the project's containers, network and volumes; the spool folder stays."""
    runner.run(compose(pins, "down", "--remove-orphans", "--volumes"))


def _empty_spool(runner: Runner) -> None:
    runner.step(f"rm {SPOOL_DIR}/*")
    if runner.dry_run or not SPOOL_DIR.is_dir():
        return
    for path in sorted(SPOOL_DIR.iterdir()):
        if path.is_file():
            path.unlink()


def start_capture(runner: Runner, pins: Mapping[str, Any]) -> None:
    """Capture on: empty the spool behind a stopped Collector, then start it (as 05 §8.1 on ob)."""
    collector = str(pins["collector_container"])
    runner.run(["docker", "stop", collector])
    _empty_spool(runner)
    runner.run(["docker", "start", collector])


def stop_and_collect(runner: Runner, pins: Mapping[str, Any], capture_dir: Path) -> list[Path]:
    """Capture off: stopping the Collector flushes the file exporters; copy the spool to
    ``capture_dir/otlp/`` (the `ob` layout) and start the Collector again."""
    collector = str(pins["collector_container"])
    runner.run(["docker", "stop", collector])
    otlp = capture_dir / "otlp"
    runner.step(f"copy {SPOOL_DIR}/*.jsonl {otlp}")
    if not runner.dry_run:
        otlp.mkdir(parents=True, exist_ok=True)
        for path in sorted(SPOOL_DIR.glob("*.jsonl")):
            shutil.copyfile(path, otlp / path.name)
    runner.run(["docker", "start", collector])
    return sorted(otlp.glob("*.jsonl")) if otlp.is_dir() else []


def versions(runner: Runner, pins: Mapping[str, Any]) -> dict[str, Any]:
    """Tool versions and the image + repo digest of every running project container (05 §2.3)."""
    label = f"label=com.docker.compose.project={pins['project']}"
    images = sorted(set(runner.run(["docker", "ps", "--filter", label, "--format", "{{.Image}}"]).split()))
    digests = (
        runner.run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", *images]).splitlines()
        if images
        else []
    )
    return {
        "docker_server": runner.run(["docker", "version", "--format", "{{.Server.Version}}"]).strip(),
        "docker_compose": runner.run(["docker", "compose", "version", "--short"]).strip(),
        "otel_demo": pins["demo"]["version"],
        "images": [f"{image}\t{d.strip()}" for image, d in zip(images, digests, strict=False)],
    }
