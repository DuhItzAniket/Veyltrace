# syntax=docker/dockerfile:1
# Veyltrace gateway, server setup (mode c of ADR 20261204-ak-connections-and-security, #685).
# Build from the repository root:
#
#   docker build -f deploy/docker/Dockerfile \
#     --build-arg VEYLTRACE_CODE_COMMIT=$(git rev-parse HEAD) -t veyltrace:1.0.1 .
#
# Three stages: the console build (node + pnpm), the engine install (uv into a venv, the same
# package set as apps/veyltrace/scripts/build_runtime.py: every workspace member except
# veyltrace-bench), and the runtime image. The image holds no datasets, runs, keys or tokens:
# all of those live in the /data volume (AGENTS Never 6). See deploy/docker/README.md.

ARG NODE_IMAGE=node:24-bookworm-slim
# The CPython patch release the desktop runtime pins (build_runtime.py PYTHON_VERSION), so
# run_manifest.env.python matches a desktop install.
ARG PYTHON_IMAGE=python:3.12.13-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.0

# ---------------------------------------------------------------------------------------------
# Stage 1: the console (pnpm -C console build). It imports its API types from
# contracts/generated/ts, so that directory comes along.
FROM ${NODE_IMAGE} AS console
ENV CI=true
WORKDIR /src
COPY console/package.json console/pnpm-lock.yaml console/
# pnpm at exactly the version console/package.json's packageManager names ("pnpm@<version>").
RUN npm install -g "$(node -p "require('./console/package.json').packageManager")" \
 && pnpm --version
RUN pnpm -C console install --frozen-lockfile
COPY contracts/generated/ts/ contracts/generated/ts/
COPY console/ console/
RUN pnpm -C console build

# ---------------------------------------------------------------------------------------------
FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------------------------
# Stage 2: the engine, installed the way the desktop runtime is (build_runtime.install_wheels):
# the locked third-party wheels, hash-checked, then the workspace members built as wheels. Real
# installs (not editable) keep dist-info entry points and contract data files working.
FROM ${PYTHON_IMAGE} AS engine
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1
WORKDIR /src
# The workspace root and every member's pyproject.toml (uv needs them all to read the lock);
# of bench only its pyproject.toml is in the build context (.dockerignore).
COPY pyproject.toml uv.lock ./
COPY contracts/generated/python/ contracts/generated/python/
COPY packages/ packages/
COPY bench/pyproject.toml bench/pyproject.toml
RUN uv venv --python /usr/local/bin/python3.12 /opt/veyltrace/venv
# Shipped members: the build_runtime.py set (all workspace members but veyltrace-bench).
ARG SHIPPED="veyltrace-contracts veyltrace-core veyltrace-infralume veyltrace-signalyth \
veyltrace-anomara veyltrace-causync veyltrace-causalith veyltrace-faultloom veyltrace-causatrix \
veyltrace-relentra veyltrace-causentra veyltrace-causivra veyltrace-llm veyltrace-gateway"
RUN set -eu; \
    export_args=""; for p in $SHIPPED; do export_args="$export_args --package $p"; done; \
    uv export --frozen --no-dev --no-emit-workspace --format requirements-txt $export_args \
        --output-file /tmp/requirements.txt; \
    uv pip install --python /opt/veyltrace/venv/bin/python --no-deps --require-hashes \
        -r /tmp/requirements.txt
RUN set -eu; \
    for p in $SHIPPED; do uv build --wheel --package "$p" --out-dir /tmp/wheels; done; \
    uv pip install --python /opt/veyltrace/venv/bin/python --no-deps --no-index /tmp/wheels/*.whl
# Hash-based pycs stay valid whatever mtimes the layer has, so the runtime (-B, read-only /opt)
# never writes bytecode.
RUN /opt/veyltrace/venv/bin/python -I -m compileall -q -j 0 --invalidation-mode unchecked-hash \
        /opt/veyltrace/venv
# Smoke test (as build_runtime.SMOKE): the gateway imports, ten engines register, no bench.
RUN /opt/veyltrace/venv/bin/python -I -B -c "\
import importlib, importlib.metadata as md, sys; \
[importlib.import_module(m) for m in ('veyltrace_gateway', 'veyltrace_core.cli', 'pyarrow', 'duckdb', 'numpy')]; \
engines = sorted(ep.name for ep in md.entry_points(group='veyltrace.engines')); \
bench = [d.metadata['Name'] for d in md.distributions() if d.metadata['Name'] == 'veyltrace-bench']; \
print('engines:', ', '.join(engines)); \
sys.exit(0 if len(engines) == 10 and not bench else 1)"

# ---------------------------------------------------------------------------------------------
# Stage 3: the runtime image.
FROM ${PYTHON_IMAGE}
# The commit the image was built from, as core's code_commit() reports it: a bare 40-hex sha for
# a clean tree. "unknown" (the default) makes every run "dirty" and never reused (pipeline.build_stamp).
ARG VEYLTRACE_CODE_COMMIT=unknown
ARG UID=10001
ARG GID=10001

RUN groupadd --system --gid "${GID}" veyltrace \
 && useradd --system --uid "${UID}" --gid "${GID}" --home-dir /home/veyltrace --create-home \
        --shell /usr/sbin/nologin veyltrace \
 && mkdir -p /data \
 && chown "${UID}:${GID}" /data \
 && chmod 0700 /data

COPY --from=engine /opt/veyltrace/venv /opt/veyltrace/venv
# config/ byte for byte (as build_runtime.copy_config), so config hashes match a checkout's.
COPY config/ /opt/veyltrace/config/
# gateway.api.console_dist ("console/dist") resolves against the config directory's parent, so
# /opt/veyltrace/console/dist is also the default; --console-dist below names it explicitly.
COPY --from=console /src/console/dist/ /opt/veyltrace/console/dist/
COPY LICENSE NOTICE /opt/veyltrace/

ENV PATH="/opt/veyltrace/venv/bin:${PATH}" \
    VEYLTRACE_DATA=/data \
    VEYLTRACE_CONFIG_DIR=/opt/veyltrace/config \
    VEYLTRACE_CODE_COMMIT=${VEYLTRACE_CODE_COMMIT} \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    PYTHONUNBUFFERED=1

USER ${UID}:${GID}
WORKDIR /home/veyltrace
# Datasets, runs, the TLS certificate and key, paired devices, pairing codes and the audit log.
VOLUME ["/data"]
EXPOSE 8443

# /api/v1/health needs no token. The gateway speaks HTTPS only off loopback (its self-signed
# certificate is made on first start), so this probes over TLS without verification, using only
# Python's ssl (the slim image has no curl).
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
  CMD ["python", "-I", "-c", "import ssl, urllib.request as u; c = ssl.create_default_context(); c.check_hostname = False; c.verify_mode = ssl.CERT_NONE; u.urlopen('https://127.0.0.1:8443/api/v1/health', context=c, timeout=8).read()"]

# Same interpreter flags as the desktop app's start (apps/veyltrace/AGENTS.md rule 3). The
# arguments are CMD so `docker run <image> pair ...` and `devices ...` work too.
ENTRYPOINT ["python", "-I", "-X", "utf8", "-B", "-m", "veyltrace_gateway"]
CMD ["--host", "0.0.0.0", "--port", "8443", "--allow-lan", "--console-dist", "/opt/veyltrace/console/dist"]
