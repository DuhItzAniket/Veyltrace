"""Start or stop a lab profile (05 §3, §4).

    uv run python lab/up.py --profile ob [--dry-run]
    uv run python lab/up.py --profile ob --live-export [URL]   # live demo only (06 §3.3)
    uv run python lab/up.py --profile ob --down
    uv run python lab/up.py --vendor          # download and hash the pinned OB manifest
    uv run python lab/up.py --profile otel [--dry-run]       # OpenTelemetry Demo on Compose
    uv run python lab/up.py --profile otel --down
    uv run python lab/up.py --vendor --profile otel           # vendor the pinned demo files

The `ob` and `otel` profiles never run together (02 §10): each refuses while the other is up.
`--live-export` adds the Collector's otlp_http exporter to the gateway (default URL:
`gateway_otlp_endpoint` in pins.yaml); without it the committed Collector manifest is applied
unchanged, as every capture campaign needs. Running `up` again without it switches export off.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from vlab import LAB_DIR
from vlab import compose as otel
from vlab.cluster import (
    COLLECTOR_FILE,
    OB_DIR,
    collector_manifest_live,
    helm,
    kubectl,
    live_endpoint_problem,
    load_pins,
    manifest_path,
    manifest_problem,
    sums_path,
)
from vlab.shell import Runner

TOOLS = ("docker", "kind", "kubectl", "helm")
#: The `otel` profile drives only Docker (Compose is its plugin); `kind` is not needed even for the
#: mutual-exclusion check, which looks for the kind node container.
OTEL_TOOLS = ("docker",)
#: Compose project of the OpenTelemetry Demo (`otel` profile); `lab/up.py` passes it with
#: --project-name on every call (lab/otel/pins.yaml `project`).
OTEL_PROJECT = str(otel.load_pins()["project"])
#: Readiness waits. First start pulls every image; Chaos Mesh alone took > 5 min from ghcr.io on
#: 2026-11-09, so its wait is 15 min (measured once, generous).
CHAOS_TIMEOUT = "900s"
COLLECTOR_TIMEOUT = "300s"
APP_TIMEOUT = "900s"


def kind_cluster_exists(runner: Runner, pins: Mapping[str, Any]) -> bool:
    if runner.dry_run:
        runner.run(["kind", "get", "clusters"])
        return False
    return str(pins["cluster_name"]) in runner.run(["kind", "get", "clusters"]).split()


def otel_project_up(runner: Runner) -> bool:
    out = runner.run(["docker", "compose", "ls", "--format", "json"])
    if runner.dry_run or not out.strip():
        return False
    return any(p.get("Name") == OTEL_PROJECT for p in json.loads(out))


def missing_tools(*, down: bool = False, profile: str = "ob") -> list[str]:
    """Tools the action needs that are not on PATH; deleting the cluster needs only kind."""
    tools = OTEL_TOOLS if profile == "otel" else ("kind",) if down else TOOLS
    return [t for t in tools if shutil.which(t) is None]


def up_ob(runner: Runner, pins: Mapping[str, Any], live_export: str | None = None) -> int:
    problem = manifest_problem(pins)
    if problem:
        print(f"up: {problem}", file=sys.stderr)
        return 1
    if otel_project_up(runner):
        print(f"up: refusing: Compose project {OTEL_PROJECT!r} (profile otel) is running", file=sys.stderr)
        return 1
    if not kind_cluster_exists(runner, pins):
        runner.run(["kind", "create", "cluster", "--config", str(OB_DIR / "kind.yaml"), "--wait", "120s"])
    chaos = pins["chaos_mesh"]
    runner.run(["helm", "repo", "add", "chaos-mesh", str(chaos["repo"]), "--force-update"])
    runner.run(
        helm(
            pins,
            "upgrade", "--install", "chaos-mesh", str(chaos["chart"]),
            "--namespace", str(pins["chaos_namespace"]), "--create-namespace",
            "--version", str(chaos["version"]),
            "--values", str(OB_DIR / "chaos-mesh-values.yaml"),
            "--wait", "--timeout", CHAOS_TIMEOUT,
        )
    )  # fmt: skip
    obs = str(pins["obs_namespace"])
    if live_export is None:
        runner.run(kubectl(pins, "apply", "-f", str(COLLECTOR_FILE)))
    else:
        runner.run(kubectl(pins, "apply", "-f", "-"), stdin=collector_manifest_live(live_export))
    runner.run(
        kubectl(
            pins, "-n", obs, "rollout", "status", "deploy/veyllab-collector", f"--timeout={COLLECTOR_TIMEOUT}"
        )
    )
    app = str(pins["app_namespace"])
    runner.run(kubectl(pins, "apply", "-k", str(OB_DIR / "overlay")))
    runner.run(
        kubectl(
            pins,
            "-n",
            app,
            "wait",
            "--for=condition=available",
            "deploy",
            "--all",
            f"--timeout={APP_TIMEOUT}",
        )
    )
    print("up: profile ob ready; frontend at http://127.0.0.1:8080/")
    return 0


def down_ob(runner: Runner, pins: Mapping[str, Any]) -> int:
    runner.run(["kind", "delete", "cluster", "--name", str(pins["cluster_name"])])
    return 0


def up_otel(runner: Runner, ob_pins: Mapping[str, Any]) -> int:
    """Start the OpenTelemetry Demo with the VeylLab overlay (05 §4); never next to profile ob."""
    pins = otel.load_pins()
    if problem := otel.vendor_problem(pins):
        print(f"up: {problem}", file=sys.stderr)
        return 1
    node = str(ob_pins["node_container"])
    if otel.kind_node_exists(runner, node):
        print(f"up: refusing: kind node {node!r} (profile ob) exists; run `lab/up.py --profile ob --down`",
              file=sys.stderr)  # fmt: skip
        return 1
    otel.up(runner, pins)
    print(f"up: profile otel ready; frontend at {pins['frontend_url']}")
    return 0


def down_otel(runner: Runner) -> int:
    otel.down(runner, otel.load_pins())
    return 0


def vendor(pins: Mapping[str, Any]) -> int:
    """Download the pinned OB release manifest and record its SHA-256 (05 §3.2)."""
    url = str(pins["online_boutique"]["manifest_url"])
    with urllib.request.urlopen(url, timeout=60) as resp:
        body: bytes = resp.read()
    digest = hashlib.sha256(body).hexdigest()
    target = manifest_path(pins)
    target.write_bytes(body)
    sums_path(pins).write_text(f"{digest}  {target.name}\n", encoding="utf-8", newline="\n")
    print(f"vendored {target.relative_to(LAB_DIR)} sha256={digest}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lab/up.py", description=__doc__.splitlines()[0])
    ap.add_argument("--profile", choices=("ob", "otel"))
    ap.add_argument("--down", action="store_true", help="delete the profile's cluster or Compose project")
    ap.add_argument("--dry-run", action="store_true", help="print every command; touch nothing")
    ap.add_argument("--vendor", action="store_true",
                    help="download the pinned OB manifest (with --profile otel: the demo files)")  # fmt: skip
    ap.add_argument(
        "--live-export", nargs="?", const="", metavar="URL",
        help="also export OTLP/HTTP JSON to the gateway (live demo; default: pins gateway_otlp_endpoint)",
    )  # fmt: skip
    args = ap.parse_args(argv)
    pins = load_pins()
    if args.vendor:
        return otel.vendor(otel.load_pins()) if args.profile == "otel" else vendor(pins)
    if args.profile is None:
        ap.error("--profile is required unless --vendor is given")
    if not args.dry_run and (missing := missing_tools(down=args.down, profile=args.profile)):
        print(f"up: missing tools on PATH: {', '.join(missing)} (05 §2)", file=sys.stderr)
        return 1
    live_export: str | None = args.live_export
    if live_export is not None and args.profile == "otel":
        print("up: --live-export is built for profile ob only (06 §3.3)", file=sys.stderr)
        return 1
    if live_export is not None:
        live_export = live_export or str(pins["gateway_otlp_endpoint"])
        if problem := live_endpoint_problem(live_export):
            print(f"up: {problem}", file=sys.stderr)
            return 1
    runner = Runner(dry_run=args.dry_run)
    if args.profile == "otel":
        return down_otel(runner) if args.down else up_otel(runner, pins)
    return down_ob(runner, pins) if args.down else up_ob(runner, pins, live_export)


if __name__ == "__main__":
    sys.exit(main())
