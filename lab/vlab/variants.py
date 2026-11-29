"""Locally built image variants for F12, bad deploy (05 §6, §11).

Each variant is a build context ``lab/ob/variants/<name>/`` whose Dockerfile starts from the
vendored image (name@digest) and changes one line. The campaign builds every variant a plan needs
with ``docker build``, loads it into the kind node with ``kind load docker-image`` and deploys it
with ``kubectl set image``, which the Collector's k8s_objects receiver records as a real `deploy`
change (05 §7). Tags are neutral, ``veyllab/<service>:r-<hash8>``, where the hash covers the build
context and arguments, so the tag names neither the variant nor the fault (05 §11). Images are
never committed (AGENTS §4.6); only these build contexts are.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vlab import LAB_DIR
from vlab.shell import Runner

VARIANTS_DIR = LAB_DIR / "ob" / "variants"
#: F12's target: productcatalogservice is the one OB service whose two variants are one-line
#: changes to the vendored image (an environment value and a data file), no source build needed.
TARGETS = ("productcatalogservice",)


@dataclass(frozen=True)
class Spec:
    """A variant's build: which level parameters become build arguments, and whether the build
    needs the base image's working directory (read with ``docker image inspect``)."""

    params: tuple[str, ...] = ()
    needs_workdir: bool = False


SPECS: Mapping[str, Spec] = {
    "latency": Spec(params=("extra_latency",)),
    "empty-catalog": Spec(needs_workdir=True),
}


@dataclass(frozen=True)
class Image:
    variant: str
    target: str
    base: str  # vendored name@digest
    tag: str
    build_args: tuple[tuple[str, str], ...]  # static arguments; CATALOG_DIR is added at build time
    context: Path


def _context_digest(context: Path) -> str:
    """SHA-256 over the context's files (path and LF-normalised bytes), in sorted order."""
    digest = hashlib.sha256()
    for path in sorted(p for p in context.rglob("*") if p.is_file()):
        digest.update(path.relative_to(context).as_posix().encode())
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def image(variant: str, *, target: str, base: str, params: Mapping[str, Any]) -> Image:
    """The image ``variant`` of ``target`` built on ``base``, with its neutral tag."""
    if variant not in SPECS:
        raise ValueError(f"image variant {variant!r} is not one of {sorted(SPECS)}")
    if target not in TARGETS:
        raise ValueError(f"image variants exist only for {list(TARGETS)}, not {target!r}")
    context = VARIANTS_DIR / variant
    args = (("BASE", base), *((p.upper(), str(params[p])) for p in SPECS[variant].params))
    stamp = json.dumps({"context": _context_digest(context), "args": args}, sort_keys=True)
    tag = f"veyllab/{target}:r-{hashlib.sha256(stamp.encode()).hexdigest()[:8]}"
    return Image(variant, target, base, tag, args, context)


def build_commands(img: Image, *, cluster: str, workdir: str | None = None) -> list[list[str]]:
    """``docker build`` and ``kind load`` for ``img``; ``workdir`` is the base image's working
    directory when the variant needs it."""
    args = list(img.build_args)
    if SPECS[img.variant].needs_workdir:
        if not workdir:
            raise ValueError(f"variant {img.variant!r} needs the base image's working directory")
        args.append(("CATALOG_DIR", workdir.rstrip("/") or "/"))
    build = ["docker", "build", "--tag", img.tag]
    for key, value in args:
        build += ["--build-arg", f"{key}={value}"]
    return [[*build, str(img.context)], ["kind", "load", "docker-image", img.tag, "--name", cluster]]


def workdir_command(img: Image) -> list[str]:
    """Print the (pulled) base image's working directory, where the catalog file lives."""
    return ["docker", "image", "inspect", "--format", "{{.Config.WorkingDir}}", img.base]


def prepare(runner: Runner, images: Iterable[Image], *, cluster: str) -> None:
    """Build every image once and load it into the kind node (05 §6 F12). A base image without a
    working directory runs from ``/``, so that is where its catalog is read."""
    for img in sorted(set(images), key=lambda i: i.tag):
        workdir = None
        if SPECS[img.variant].needs_workdir:
            runner.run(["docker", "pull", img.base])
            workdir = runner.run(workdir_command(img)).strip() or "/"
        for argv in build_commands(img, cluster=cluster, workdir=workdir):
            runner.run(argv)
