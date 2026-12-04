# Veyltrace in Docker (server setup)

This is setup **c** of [ADR 20261204-ak-connections-and-security](../../docs/adr/20261204-ak-connections-and-security.md) (#685): the gateway runs on a server or home machine, and the console in a browser and the phone app connect to it over HTTPS with a device token. The image runs `python -I -X utf8 -B -m veyltrace_gateway --host 0.0.0.0 --port 8443 --allow-lan` as a non-root user (uid 10001). It holds the engine (every workspace package except `veyltrace-bench`), `config/` byte for byte, and the built console.

**The image contains no datasets, runs, keys or tokens.** Everything the gateway writes lives in the `/data` volume.

> **Never forward port 8443 to the internet.** Reach it over your LAN, a VPN or a tailnet. Pairing codes, rate limits and tokens protect the API. They do not make it safe to expose to the internet.

## Build

Build from the repository root, from a clean tree, so runs carry the commit and are not marked dirty:

```sh
docker build -f deploy/docker/Dockerfile \
  --build-arg VEYLTRACE_CODE_COMMIT=$(git rev-parse HEAD) \
  -t veyltrace:1.0.1 .
```

Or build with Compose (the same build, plus the volume and restart policy):

```sh
VEYLTRACE_CODE_COMMIT=$(git rev-parse HEAD) docker compose -f deploy/docker/compose.yaml build
```

On Windows PowerShell, set the variable with `$env:VEYLTRACE_CODE_COMMIT = git rev-parse HEAD` first.

If you leave out `VEYLTRACE_CODE_COMMIT`, it defaults to `unknown`. Every run is then reported as dirty and never reused (`veyltrace_core.pipeline.build_stamp`). For a tree with local edits, pass the value core reports, `<sha>+dirty.<hex>`.

## Run

```sh
docker compose -f deploy/docker/compose.yaml up -d
docker compose -f deploy/docker/compose.yaml logs -f veyltrace
```

Without Compose:

```sh
docker volume create veyltrace-data
docker run -d --name veyltrace --restart unless-stopped \
  -p 127.0.0.1:8443:8443 -v veyltrace-data:/data veyltrace:1.0.1
```

### Open the port to your network

Both commands above publish port 8443 on the host's `127.0.0.1` only, so at first only the host itself can reach the gateway. To let phones and other computers in, publish it on one of the host's own addresses instead:

- Compose: in `compose.yaml`, change `"127.0.0.1:8443:8443"` to `"<LAN or tailnet address>:8443:8443"`, for example `"192.168.1.20:8443:8443"` or `"100.x.y.z:8443:8443"`, and run `docker compose -f deploy/docker/compose.yaml up -d` again.
- `docker run`: use `-p <LAN or tailnet address>:8443:8443`.

Publishing on one address keeps the port off the host's other interfaces (a public one on a VPS, for example). `"8443:8443"` without an address publishes it on every interface.

**Docker's published ports bypass the host's firewall.** Docker inserts its own iptables rules ahead of ufw's and firewalld's, so a firewall that allows only SSH still lets a published port through. Your firewall does not protect this port: the address you publish it on does. On a server with a public address, publish on the LAN or tailnet address only, never on all interfaces.

On first start the gateway generates a self-signed certificate in `/data/gateway/tls/`. It then logs the URL and the certificate's SHA-256 fingerprint (`devices connect to ...; certificate SHA-256: ...`). Off loopback it speaks HTTPS only, and every API route except `GET /api/v1/health` and the pairing claim needs a device token. The container's health check calls `/api/v1/health` over TLS from inside the container.

Compose prefixes the volume with its project name, so the volume is `veyltrace_veyltrace-data`.

## Data

The image ships no datasets. Use one of these two ways to get them into `/data`:

- Fetch them inside the container (this needs network access):
  `docker exec -it veyltrace veyltrace data fetch rcaeval --suite re2-ob` or `docker exec -it veyltrace veyltrace data fetch synth`
- Copy or mount an existing data root. To use a host directory instead of the named volume, replace the volume line with `- /srv/veyltrace-data:/data` and make that directory writable by uid 10001 (`sudo chown -R 10001:10001 /srv/veyltrace-data`).

Runs are written to `/data/runs/` (`core.paths.runs` is resolved under the data root).

## Pair a device

Make a one-time pairing code and scan its QR code with the phone app. You can also type the URL and the code on the app's Connection screen, or in the console's Connection screen in a browser.

```sh
docker exec -it veyltrace python -m veyltrace_gateway pair \
  --host 0.0.0.0 --port 8443 --url https://<server name or LAN address>:8443
```

- `--url` must be the address *other devices* use: the server's LAN address, DNS name or tailnet name. Do not use the container's own address, which the gateway would otherwise detect.
- `--host 0.0.0.0 --port 8443` tell `pair` which listener the running gateway uses (the image's arguments, not `gateway.yaml`'s loopback defaults). Without them, the code carries **no certificate fingerprint**, and the phone cannot pin the self-signed certificate.
- Add `--admin` for a device that may itself pair and revoke devices. Add `--json` or `--no-qr` for text-only output.
- The code is valid for 5 minutes (`security.pairing_ttl_s`) and works once. Check that the fingerprint the device shows matches the one `pair` printed.

A browser will warn about the self-signed certificate. Compare the fingerprint it shows with the one the gateway logged before you accept it. Safari on macOS and iOS may refuse the certificate even then, because Apple limits server certificates to 825 days and this one is valid for 5 years (*not tested*); use another browser there. The phone app pins the certificate and is not affected.

### Pairing URL in the console

The console's Devices page makes codes with the gateway's own idea of its URL: `api.public_url`, otherwise `https://<container address>:8443`. Inside Docker that container address is wrong for other devices. `api.public_url` has no environment override, so set it in a mounted config directory:

```sh
cp -r config deploy/docker/config          # from the same commit as the image
# edit deploy/docker/config/gateway.yaml:   public_url: "https://<server name or LAN address>:8443"
```

Then uncomment `- ./config:/opt/veyltrace/config:ro` in `compose.yaml` and run `docker compose -f deploy/docker/compose.yaml up -d`. Keep the rest of the directory identical to the image's `config/`, because the engine sections enter every run's config lock. `gateway.yaml` never does. `deploy/docker/config/` is outside the Docker build context.

## Devices, revocation and the audit log

```sh
docker exec veyltrace python -m veyltrace_gateway devices            # list
docker exec veyltrace python -m veyltrace_gateway devices revoke <device_id>
docker exec veyltrace python -m veyltrace_gateway audit verify       # check the hash chain
```

A revoke takes effect on the device's next request, in the running gateway too.

## Where things live (the `/data` volume)

| Path | What |
|---|---|
| `/data/gateway/tls/cert.pem`, `key.pem` | the self-signed certificate and its private key (owner-only) |
| `/data/gateway/devices/` | one file per paired device (token stored only as SHA-256) |
| `/data/gateway/pairing/` | pending pairing codes (SHA-256 only) |
| `/data/gateway/audit.log`, `audit.1.log` … `audit.5.log` | the hash-chained audit log (rotated at `security.audit_max_mb`; `security.audit_keep_files` older files are kept) |
| `/data/runs/` | run directories |
| `/data/<datasets>`, `/data/answer_keys/` | fetched datasets and their evaluation-only answer keys |

To use a certificate from your own CA instead, put the PEM files in the volume. Then set `api.tls_cert`/`api.tls_key` in a mounted `gateway.yaml` (relative paths resolve under `/data`).

## Rotate the certificate

Delete the generated files and restart. The gateway makes a new certificate and writes `tls_certificate_created` to the audit log. **Every device must pair again**, because the pinned fingerprint changes.

```sh
docker exec veyltrace sh -c 'rm -f /data/gateway/tls/cert.pem /data/gateway/tls/key.pem'
docker restart veyltrace
docker exec -it veyltrace python -m veyltrace_gateway pair --host 0.0.0.0 --port 8443 --url https://<host>:8443
```

To also cut off the old tokens, revoke the devices before you pair them again.

## Back up

Stop the gateway so no run or audit line is half-written, archive the volume, then start it again:

```sh
docker stop veyltrace
docker run --rm -v veyltrace_veyltrace-data:/data:ro -v "$PWD":/backup python:3.12.13-slim-bookworm \
  tar czf /backup/veyltrace-data.tgz -C /data .
docker start veyltrace
```

(With plain `docker run`, the volume is `veyltrace-data`.) The archive contains the TLS private key and the device registry, so store it like a secret. Restoring it brings back the same certificate, so paired devices keep working. Datasets can be fetched again, so you may leave them out (`--exclude=./<dataset dir>`).

## Limits of this setup

- The live OTLP receiver (`live.enabled`, off by default) binds loopback inside the container and has no auth, so a Collector outside the container cannot reach it. Live demos use the desktop setups (`docs/guide/live-setup.md`).
- AI-on runs need an LLM runtime the container can reach. `config/llm.yaml` points at `http://127.0.0.1:11434`, which inside the container is the container itself, where no runtime runs. Keep runs at AI off (`jobs.default_ai_mode: off`, the default). The image does not cover pointing `llm.yaml` at another host: that needs `VEYLTRACE_ALLOW_REMOTE_LLM=1`, and `base_url` enters every run's config lock.
