"""#685 Phase 2 (06 §3.6; ADR 20261204-ak-connections-and-security): per-device tokens, one-time
pairing codes, the LAN listener, TLS pinning data, rate limits, CSRF and the audit log.

Requests go through ASGI in-process, as in test_security.py.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization

from veyltrace_core.config import DATA_ENV, load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.testing import repo_root
from veyltrace_gateway import __main__ as cli
from veyltrace_gateway import pair
from veyltrace_gateway.app import create_app, disk_security, memory_security
from veyltrace_gateway.audit import AuditLog, verify
from veyltrace_gateway.auth import store_token, token_path
from veyltrace_gateway.devices import DeviceRegistry, NotRenamable, clean_name, token_sha256
from veyltrace_gateway.fixtures import create_fixture_app
from veyltrace_gateway.guard import LanInfo, ListenerTag, RateLimiter
from veyltrace_gateway.listeners import plan_listeners
from veyltrace_gateway.live import live_event_stream
from veyltrace_gateway.pairing import PairingCodes, normalise_code
from veyltrace_gateway.pairing_routes import pair_payload
from veyltrace_gateway.session import LiveEvents
from veyltrace_gateway.settings import (
    GatewaySettings,
    RateLimit,
    auth_needed,
    is_loopback,
    lan_listener,
    load_settings,
    loopback_auth,
    settings_from,
)
from veyltrace_gateway.tls import ensure_certificate, fingerprint, format_fingerprint

CONFIG = repo_root() / "config"
Headers = list[tuple[bytes, bytes]]
JSON = (b"content-type", b"application/json")
PIN = "ab" * 32


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _settings(**changes: Any) -> GatewaySettings:
    return dataclasses.replace(
        load_settings(CONFIG), **{"console_dist": None, "health_probe": False, **changes}
    )


async def _call(
    app: Any, method: str, path: str, headers: Headers, body: bytes, client: str
) -> tuple[int, dict[bytes, bytes], bytes]:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": headers, "client": (client, 50000),
        "server": ("127.0.0.1", 8101),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    received: list[bool] = []

    async def receive() -> dict[str, Any]:
        if not received:
            received.append(True)
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], dict(start["headers"]), data


def _request(
    app: Any,
    path: str,
    headers: Headers | None = None,
    method: str = "GET",
    body: object = None,
    client: str = "127.0.0.1",
) -> tuple[int, dict[bytes, bytes], bytes]:
    raw = b"" if body is None else json.dumps(body).encode()
    hdrs = [*(headers or []), *([JSON] if body is not None else [])]
    return asyncio.run(_call(app, method, path, hdrs, raw, client))


def _bearer(token: str) -> tuple[bytes, bytes]:
    return (b"authorization", f"Bearer {token}".encode())


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    monkeypatch.setenv(DATA_ENV, str(root))
    monkeypatch.chdir(repo_root())
    return root


def _lan_app(tmp_path: Path, data: Path, **changes: Any) -> tuple[Any, Any]:
    """A loopback-bound gateway with a LAN listener (setup b), wrapped as the LAN server is."""
    settings = _settings(lan_port=8443, **changes)
    security = disk_security(settings, data, LanInfo("https://192.168.1.5:8443", PIN))
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path / "runs", security=security)
    return app, security


def _pair(app: Any, name: str = "Pixel", scope: str = "device") -> tuple[str, dict[str, Any]]:
    """Make a code on the open loopback listener (the local admin) and claim it."""
    status, headers, body = _request(app, "/api/v1/pairing", method="POST", body={"scope": scope})
    assert status == 201 and headers[b"cache-control"] == b"no-store"
    code = json.loads(body)
    status, headers, body = _request(
        ListenerTag(app, "lan"), "/api/v1/pairing/claim", method="POST",
        body={"code": code["code"], "name": name}, client="192.168.1.20",
    )  # fmt: skip
    assert status == 201 and headers[b"cache-control"] == b"no-store", body
    claim = json.loads(body)
    return claim["token"], claim["device"]


# --- devices -----------------------------------------------------------------------------------


def test_device_tokens_are_stored_hashed_and_revoked_at_once(tmp_path: Path) -> None:
    gw = tmp_path / "gateway"
    registry = DeviceRegistry(gw)
    token, device = registry.add("Pixel 8", "device")
    stored = (gw / "devices" / f"{device.device_id}.json").read_text(encoding="utf-8")
    assert token not in stored and token_sha256(token) in stored
    assert registry.authenticate(token) == device
    assert registry.authenticate("wrong") is None
    other = DeviceRegistry(gw)  # the CLI, in another process
    assert other.revoke(device.device_id) == device
    assert registry.authenticate(token) is None  # the gateway sees the deletion on its next check


def test_malformed_device_files_are_skipped_not_fatal(tmp_path: Path) -> None:
    gw = tmp_path / "gateway"
    registry = DeviceRegistry(gw)
    token, _ = registry.add("ok", "device")
    (gw / "devices" / "0123456789abcdef.json").write_text("{not json", encoding="utf-8")
    (gw / "devices" / "fedcba9876543210.json").write_text('{"device_id": "x"}', encoding="utf-8")
    fresh = DeviceRegistry(gw)
    assert fresh.authenticate(token) is not None and len(fresh.devices()) == 1


def test_device_names_are_cleaned() -> None:
    assert clean_name("  Pixel\n8\x00 ") == "Pixel 8"
    assert clean_name("") == "Unnamed device"
    assert len(clean_name("x" * 500)) == 64


def test_legacy_token_migrates_as_a_revocable_device(tmp_path: Path) -> None:
    """Review of #685: v1.0 QR codes carried this token itself, so it gets device scope (it must
    not be able to pair new devices that would outlive revoking it)."""
    store_token("old-token", token_path(tmp_path))
    registry = DeviceRegistry(tmp_path / "gateway")
    device = registry.authenticate("old-token")
    assert device is not None and device.legacy and device.scope == "device"
    assert registry.revoke(device.device_id) == device
    assert not token_path(tmp_path).exists() and registry.authenticate("old-token") is None


def test_last_seen_is_flushed_at_most_every_interval(tmp_path: Path) -> None:
    clock = Clock()
    registry = DeviceRegistry(tmp_path / "gateway", flush_s=60, clock=clock)
    token, device = registry.add("p", "device")
    seen = tmp_path / "gateway" / "last_seen.json"
    claimed = int(clock.now)
    # The claim is written at once (#685 camera check: a phone used only in its first minute showed
    # "Last seen: Not yet" after a restart), later uses at most once per interval.
    assert json.loads(seen.read_text(encoding="utf-8")) == {device.device_id: claimed}
    clock.now += 10
    registry.authenticate(token)
    assert json.loads(seen.read_text(encoding="utf-8")) == {device.device_id: claimed}
    clock.now += 61
    registry.authenticate(token)
    assert json.loads(seen.read_text(encoding="utf-8")) == {device.device_id: int(clock.now)}
    assert token not in seen.read_text(encoding="utf-8")


def test_the_gateway_writes_last_seen_when_it_shuts_down(tmp_path: Path) -> None:
    # #685 camera check: uses inside the flush interval were lost when the gateway stopped.
    clock = Clock()
    settings = _settings()
    registry = DeviceRegistry(tmp_path / "gateway", flush_s=60, clock=clock)
    security = disk_security(settings, tmp_path / "data")
    security.devices = registry
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path / "runs", security=security)
    token, device = registry.add("p", "device")
    seen = tmp_path / "gateway" / "last_seen.json"

    async def serve_once() -> None:
        async with app.router.lifespan_context(app):
            clock.now += 10
            assert registry.authenticate(token) == device
            assert json.loads(seen.read_text(encoding="utf-8"))[device.device_id] == int(clock.now) - 10

    asyncio.run(serve_once())
    assert json.loads(seen.read_text(encoding="utf-8")) == {device.device_id: int(clock.now)}

    # The fixture gateway (`--fixtures`) authenticates devices too, so it flushes the same way.
    fixtures = create_fixture_app(
        settings, repo_root() / "console" / "src" / "fixtures", config_dir=CONFIG, security=security
    )

    async def serve_fixtures() -> None:
        async with fixtures.router.lifespan_context(fixtures):
            clock.now += 10
            assert registry.authenticate(token) == device

    asyncio.run(serve_fixtures())
    assert json.loads(seen.read_text(encoding="utf-8")) == {device.device_id: int(clock.now)}


# --- pairing codes -----------------------------------------------------------------------------


def test_codes_work_once_expire_and_read_back_loosely(tmp_path: Path) -> None:
    clock = Clock()
    codes = PairingCodes(tmp_path / "gateway", ttl_s=300, max_failures=20, clock=clock)
    code, expires = codes.create()
    assert expires == clock.now + 300 and len(code) == 11 and code[5] == "-"
    assert code.replace("-", "") not in "".join(p.name for p in (tmp_path / "gateway" / "pairing").iterdir())
    assert codes.claim(f"  {code.lower()} ").outcome == "ok"
    assert codes.claim(code).outcome == "refused"  # replayed
    late, _ = codes.create()
    clock.now += 301
    assert codes.claim(late).outcome == "refused"  # expired
    assert normalise_code("abcde-fghjk") == "ABCDEFGHJK"
    assert normalise_code("0oIl1-22222") == "00111" + "22222"
    assert normalise_code("ABCDE-FGHJU") is None and normalise_code("short") is None


def test_a_code_made_by_the_cli_works_in_a_running_gateway(tmp_path: Path) -> None:
    gateway = PairingCodes(tmp_path / "gateway", ttl_s=300, max_failures=20)
    cli_side = PairingCodes(tmp_path / "gateway", ttl_s=300, max_failures=20)
    code, _ = cli_side.create("admin")
    result = gateway.claim(code)
    assert (result.outcome, result.scope) == ("ok", "admin")


def test_too_many_wrong_codes_cancel_every_pending_code(tmp_path: Path) -> None:
    codes = PairingCodes(tmp_path / "gateway", ttl_s=300, max_failures=3)
    good, _ = codes.create()
    assert codes.claim("AAAAA-AAAAA").outcome == "refused"
    assert codes.claim("AAAAA-AAAAB").outcome == "refused"
    assert codes.claim("AAAAA-AAAAC").outcome == "cancelled"
    assert codes.pending() == 0 and codes.claim(good).outcome == "refused"


def test_old_wrong_codes_stop_counting_after_a_code_lifetime(tmp_path: Path) -> None:
    """Review of #685: the failure count never reset, so typos over months cancelled codes."""
    clock = Clock()
    codes = PairingCodes(tmp_path / "gateway", ttl_s=300, max_failures=3, clock=clock)
    codes.claim("AAAAA-AAAAA")
    codes.claim("AAAAA-AAAAB")
    clock.now += 301
    later, _ = codes.create()
    assert codes.claim("AAAAA-AAAAC").outcome == "refused"  # only 1 failure in the window
    assert codes.claim(later).outcome == "ok"


# --- the pairing and device routes -------------------------------------------------------------


def test_pairing_flow_gives_each_device_its_own_revocable_token(tmp_path: Path, data: Path) -> None:
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    status, _, body = _request(app, "/api/v1/pairing", method="POST")
    code = json.loads(body)
    assert status == 201 and code["url"] == "https://192.168.1.5:8443" and code["fingerprint"] == PIN
    assert json.loads(code["payload"]) == {
        "code": code["code"], "fp": PIN, "url": "https://192.168.1.5:8443", "veyltrace_pair": 2,
    }  # fmt: skip
    assert code["qr_svg"].startswith("<svg") and code["reachable_off_machine"] is True
    assert "token" not in code["payload"]
    first, device = _pair(app, "Pixel 8")
    second, _ = _pair(app, "Tablet")
    assert first != second and device["scope"] == "device" and device["current"]
    assert _request(lan, "/api/v1/datasets")[0] == 401  # the LAN listener always needs a token
    assert _request(lan, "/api/v1/datasets", [_bearer(first)])[0] == 200
    assert _request(lan, "/api/v1/devices", [_bearer(first)])[0] == 403  # not an admin
    listed = json.loads(_request(app, "/api/v1/devices")[2])
    assert sorted(d["name"] for d in listed["items"]) == ["Pixel 8", "Tablet"]  # same second: by id
    assert listed["pairing_url"] == "https://192.168.1.5:8443" and listed["fingerprint"] == PIN
    assert all("token" not in json.dumps(d) or "token_sha" not in json.dumps(d) for d in listed["items"])
    status, _, body = _request(app, f"/api/v1/devices/{device['device_id']}/revoke", method="POST")
    assert status == 200 and json.loads(body)["name"] == "Pixel 8"
    assert _request(lan, "/api/v1/datasets", [_bearer(first)])[0] == 401  # revoked: refused now
    assert _request(lan, "/api/v1/datasets", [_bearer(second)])[0] == 200  # the other still works
    assert _request(app, f"/api/v1/devices/{device['device_id']}/revoke", method="POST")[0] == 404


def test_revoke_from_the_cli_bites_a_running_gateway(
    tmp_path: Path, data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, device = _pair(app)
    assert _request(lan, "/api/v1/datasets", [_bearer(token)])[0] == 200
    assert cli.main(["devices", "revoke", device["device_id"]]) == 0
    assert "Revoked" in capsys.readouterr().out
    assert _request(lan, "/api/v1/datasets", [_bearer(token)])[0] == 401


def test_an_admin_device_may_pair_and_revoke_from_the_lan(tmp_path: Path, data: Path) -> None:
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    admin, _ = _pair(app, "Laptop browser", scope="admin")
    status, _, body = _request(lan, "/api/v1/pairing", [_bearer(admin)], method="POST")
    assert status == 201 and json.loads(body)["scope"] == "device"


def test_wrong_expired_and_replayed_codes_get_the_same_refusal(tmp_path: Path, data: Path) -> None:
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    code = json.loads(_request(app, "/api/v1/pairing", method="POST")[2])["code"]
    claim = {"code": code, "name": "x"}
    assert _request(lan, "/api/v1/pairing/claim", method="POST", body=claim)[0] == 201
    replay = _request(lan, "/api/v1/pairing/claim", method="POST", body=claim)
    wrong = _request(lan, "/api/v1/pairing/claim", method="POST", body={"code": "AAAAA-AAAAA", "name": "x"})
    assert replay[0] == wrong[0] == 401 and replay[2] == wrong[2]
    assert json.loads(replay[2])["error"]["code"] == "pairing_refused"
    del security


def test_pairing_on_a_loopback_only_gateway_says_it_is_not_reachable(tmp_path: Path) -> None:
    app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    body = json.loads(_request(app, "/api/v1/pairing", [(b"host", b"127.0.0.1:8000")], method="POST")[2])
    assert body["reachable_off_machine"] is False and body["fingerprint"] is None
    assert body["url"] == "http://127.0.0.1:8000"


# --- rate limits ---------------------------------------------------------------------------------


def test_claim_attempts_are_rate_limited_per_address(tmp_path: Path, data: Path) -> None:
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    wrong = {"code": "AAAAA-AAAAA", "name": "x"}
    burst = load_settings(CONFIG).security.claim_limit.burst
    for _ in range(burst):
        assert _request(lan, "/api/v1/pairing/claim", method="POST", body=wrong, client="10.0.0.9")[0] == 401
    status, headers, body = _request(
        lan, "/api/v1/pairing/claim", method="POST", body=wrong, client="10.0.0.9"
    )
    assert status == 429 and int(headers[b"retry-after"]) >= 1
    assert json.loads(body)["error"]["code"] == "rate_limited"
    assert _request(lan, "/api/v1/pairing/claim", method="POST", body=wrong, client="10.0.0.10")[0] == 401


def test_failed_tokens_trip_a_per_address_lockout(tmp_path: Path, data: Path) -> None:
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, _ = _pair(app)
    burst = load_settings(CONFIG).security.auth_failure_limit.burst
    for _ in range(burst):
        assert _request(lan, "/api/v1/datasets", [_bearer("guess")], client="10.0.0.9")[0] == 401
    assert _request(lan, "/api/v1/datasets", [_bearer("guess")], client="10.0.0.9")[0] == 429
    assert _request(lan, "/api/v1/datasets", [_bearer(token)], client="10.0.0.8")[0] == 200
    log = security.audit.path.read_text(encoding="utf-8")
    lockouts = [line for line in log.splitlines() if '"rate_limited"' in line and "auth_failures" in line]
    assert len(lockouts) == 1  # one line per lockout, not one per refused request


def test_state_changing_requests_are_rate_limited(tmp_path: Path, data: Path) -> None:
    limits = dataclasses.replace(load_settings(CONFIG).security, write_limit=RateLimit(per_min=1, burst=2))
    app, _ = _lan_app(tmp_path, data, security=limits)
    codes = [_request(app, "/api/v1/live/snapshot", method="POST", body={})[0] for _ in range(3)]
    assert codes[:2] != [429, 429] and codes[2] == 429


def test_rate_limiter_refills_and_bounds_its_memory() -> None:
    clock = Clock(0.0)
    limiter = RateLimiter(clock=clock, max_keys=2)
    limit = RateLimit(per_min=60, burst=1)
    assert limiter.take("a", "x", limit) is None
    assert limiter.take("a", "x", limit) == pytest.approx(1.0)
    clock.now += 1.0
    assert limiter.take("a", "x", limit) is None
    for key in ("y", "z", "w"):
        limiter.take("a", key, limit)
    assert len(limiter._buckets) == 2


# --- CSRF ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ([(b"origin", b"https://evil.example"), JSON], 403),
        ([(b"sec-fetch-site", b"cross-site"), JSON], 403),
        ([(b"origin", b"http://127.0.0.1:8000"), (b"content-type", b"text/plain")], 403),  # a form
        (
            [(b"origin", b"http://127.0.0.1:8000"), (b"content-type", b"multipart/form-data")],
            403,
        ),
        ([(b"origin", b"http://127.0.0.1:8000"), JSON], 201),
    ],
)
def test_pairing_codes_cannot_be_minted_from_another_site_or_a_form(
    tmp_path: Path, headers: Headers, status: int
) -> None:
    app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    got, _, body = _request(app, "/api/v1/pairing", [(b"host", b"127.0.0.1:8000"), *headers], "POST")
    assert got == status, body


# --- listeners, TLS and CORS -------------------------------------------------------------------


def test_lan_listener_skips_the_host_check_and_allows_app_origins_only_there(
    tmp_path: Path, data: Path
) -> None:
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    preflight = [(b"origin", b"tauri://localhost"), (b"access-control-request-method", b"GET")]
    assert b"access-control-allow-origin" not in _request(app, "/api/v1/datasets", preflight, "OPTIONS")[1]
    assert _request(lan, "/api/v1/datasets", preflight, "OPTIONS")[1][b"access-control-allow-origin"] == (
        b"tauri://localhost"
    )
    assert _request(app, "/api/v1/health", [(b"host", b"192.168.1.5:8443")])[0] == 400
    assert _request(lan, "/api/v1/health", [(b"host", b"192.168.1.5:8443")])[0] == 200
    assert _request(app, "/api/v1/datasets")[0] == 200  # this machine, open as in v1.0


def test_generated_certificate_is_stable_and_its_fingerprint_is_the_der_hash(tmp_path: Path) -> None:
    cert, key, created = ensure_certificate(tmp_path, extra_ips=("192.168.1.5",))
    assert created and cert.parent == tmp_path / "gateway" / "tls"
    again = ensure_certificate(tmp_path)
    assert again == (cert, key, False)
    loaded = x509.load_pem_x509_certificate(cert.read_bytes())
    assert fingerprint(cert) == hashlib.sha256(loaded.public_bytes(serialization.Encoding.DER)).hexdigest()
    names = loaded.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "192.168.1.5" in {str(ip) for ip in names.get_values_for_type(x509.IPAddress)}
    assert b"PRIVATE KEY" in key.read_bytes() and b"PRIVATE KEY" not in cert.read_bytes()
    assert format_fingerprint("ab12" * 16).count(" ") == 15


def test_plan_listeners_for_each_setup(tmp_path: Path) -> None:
    desktop = plan_listeners(_settings(), tmp_path)
    assert desktop.main_tls is None and desktop.lan is None and desktop.info is None
    host = plan_listeners(_settings(lan_port=8443, public_url="https://box.lan:8443"), tmp_path)
    assert host.main_tls is None and host.lan == ("0.0.0.0", 8443) and host.lan_tls is not None
    assert host.info is not None and host.info.url == "https://box.lan:8443"
    assert host.info.fingerprint == fingerprint(Path(host.lan_tls[0])) and host.created
    server = plan_listeners(_settings(host="0.0.0.0", port=8443), tmp_path)
    assert server.main_tls == host.lan_tls and server.lan is None and not server.created
    serve = plan_listeners(_settings(public_url="https://box.tail1234.ts.net"), tmp_path)
    assert serve.info == LanInfo("https://box.tail1234.ts.net", None)  # tailscale serve: no pin
    with pytest.raises(ConfigError, match="plain HTTP"):
        plan_listeners(_settings(host="0.0.0.0", tls_auto=False), tmp_path / "other")


def _thaw(node: Any) -> Any:
    if isinstance(node, Mapping):
        return {k: _thaw(v) for k, v in cast(Mapping[str, Any], node).items()}
    if isinstance(node, list | tuple):
        return [_thaw(v) for v in cast(list[Any], node)]
    return node


def test_bad_new_settings_are_config_errors() -> None:
    for key, value in (("lan_host", "127.0.0.1"), ("lan_port", 0), ("public_url", "https://x/path")):
        changed = _thaw(load_section_file("gateway", config_dir=CONFIG))
        changed["api"][key] = value
        with pytest.raises(ConfigError, match=key):
            settings_from(changed)


# --- CLI -----------------------------------------------------------------------------------------


def test_pair_cli_prints_a_code_never_a_token(data: Path) -> None:
    out = io.StringIO()
    assert pair.main(["pair", "--json", "--lan-port", "8443"], out=out) == 0
    line = json.loads(out.getvalue())
    payload = json.loads(line["pair"])
    assert payload["veyltrace_pair"] == 2 and payload["code"] == line["code"]
    assert payload["fp"] == line["fingerprint"] == fingerprint(data / "gateway" / "tls" / "cert.pem")
    assert payload["url"].startswith("https://") and "token" not in line
    gateway = PairingCodes(data / "gateway", ttl_s=300, max_failures=20)
    assert gateway.claim(line["code"]).outcome == "ok"


def test_pair_cli_text_and_qr(data: Path) -> None:
    out = io.StringIO()
    assert pair.main(["pair", "--url", "https://box.tail1234.ts.net"], out=out) == 0
    text = out.getvalue()
    assert "Pairing code (valid 5 min, works once):" in text and "box.tail1234.ts.net" in text
    assert "▀" in text or "█" in text


def test_pair_cli_refuses_plain_http_off_loopback(data: Path) -> None:
    assert pair.main(["pair", "--url", "http://192.168.1.5:8000"], out=io.StringIO()) == 2
    assert pair.main(["pair", "--url", "ftp://x"], out=io.StringIO()) == 2
    assert pair.main(["pair", "--url", "http://127.0.0.1:8000", "--json"], out=io.StringIO()) == 0  # adb


def test_devices_cli_lists_without_secrets(data: Path) -> None:
    registry = DeviceRegistry(data / "gateway")
    token, device = registry.add("Pixel", "device")
    out = io.StringIO()
    assert pair.main(["devices", "--json"], out=out) == 0
    rows = json.loads(out.getvalue())
    assert rows[0]["device_id"] == device.device_id and token not in out.getvalue()
    assert token_sha256(token) not in out.getvalue()
    assert pair.main(["devices", "revoke", "0000000000000000"], out=io.StringIO()) == 1
    # Words after a revoke are a mistake, not a name: refused before anything is revoked.
    assert pair.main(["devices", "revoke", device.device_id, "extra"], out=io.StringIO()) == 2
    assert registry.get(device.device_id) is not None


def test_pair_payload_is_compact_and_sorted() -> None:
    assert pair_payload("https://h:1", "ABCDE-FGHJK", None) == (
        '{"code":"ABCDE-FGHJK","url":"https://h:1","veyltrace_pair":2}'
    )


# --- audit log -----------------------------------------------------------------------------------


def test_audit_log_records_security_events_without_secrets(tmp_path: Path, data: Path) -> None:
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, device = _pair(app)
    _request(lan, "/api/v1/datasets", [_bearer("guess")], client="10.0.0.7")
    _request(lan, "/api/v1/runs", [_bearer(token)], "POST", {"dataset": "synth", "case_id": "x"})
    _request(app, f"/api/v1/devices/{device['device_id']}/revoke", method="POST")
    log = security.audit.path.read_text(encoding="utf-8")
    events = [json.loads(line)["event"] for line in log.splitlines()]
    assert events == [
        "pairing_code_created", "pairing_claimed", "auth_failed", "diagnose_requested", "device_revoked",
    ]  # fmt: skip
    assert token not in log and "guess" not in log and "Bearer" not in log
    assert verify(security.audit.path) == ("ok", 5, None)


def test_audit_chain_shows_an_edited_or_removed_line(tmp_path: Path) -> None:
    path = tmp_path / "audit.log"
    log = AuditLog(path)
    for n in range(4):
        log.write("auth_failed", client=f"10.0.0.{n}")
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0] + lines[2] + lines[3])
    assert verify(path)[0] == "broken"
    path.write_bytes(lines[0] + lines[1].replace(b"10.0.0.1", b"10.0.0.9") + lines[2] + lines[3])
    assert verify(path) == ("broken", 3, 3)


def test_two_writers_keep_one_chain(tmp_path: Path) -> None:
    """Regression (#685 Docker check): the CLI and the gateway are two processes appending to one
    log; a hash cached in memory broke the chain the first time the CLI wrote in between."""
    path = tmp_path / "audit.log"
    gateway, cli_side = AuditLog(path), AuditLog(path)
    gateway.write("tls_certificate_created")
    cli_side.write("pairing_code_created", client="cli")
    gateway.write("auth_failed", client="10.0.0.1")
    cli_side.write("device_revoked", client="cli")
    gateway.write("pairing_claimed", client="10.0.0.2")
    assert verify(path) == ("ok", 5, None)


def test_audit_log_rotates_and_keeps_the_chain(tmp_path: Path) -> None:
    path = tmp_path / "audit.log"
    log = AuditLog(path, max_mb=1)
    log._max = 300
    for n in range(10):
        log.write("auth_failed", client=f"10.0.0.{n}")
    assert (tmp_path / "audit.1.log").exists() and verify(path)[0] == "ok"
    with pytest.raises(ValueError, match="unknown"):
        log.write("auth_failed", token="x")  # type: ignore[arg-type]  # a field that is not allowed


def test_audit_cli_verify(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    AuditLog(data / "gateway" / "audit.log").write("auth_failed", client="1.2.3.4")
    assert cli.main(["audit", "verify"]) == 0
    assert "chain intact" in capsys.readouterr().out


# --- live alerts stream ---------------------------------------------------------------------------


def test_live_event_stream_sends_keepalives_when_idle() -> None:
    async def collect() -> list[bytes]:
        calls = 0

        async def disconnected() -> bool:
            nonlocal calls
            calls += 1
            return calls > 6

        return [c async for c in live_event_stream(LiveEvents(10), 0, 0.001, disconnected, 0.002)]

    chunks = asyncio.run(collect())
    assert chunks[0] == b": live events\n\n" and b": keep-alive\n\n" in chunks


# --- regressions from the independent review of #685 ------------------------------------------


def test_a_valid_token_passes_while_its_address_is_locked_out(tmp_path: Path, data: Path) -> None:
    """Behind tailscale serve or a proxy every client shares one address: a noisy neighbour must
    not lock paired devices out."""
    app, _ = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, _ = _pair(app)
    burst = load_settings(CONFIG).security.auth_failure_limit.burst
    for _ in range(burst + 3):
        _request(lan, "/api/v1/datasets", [_bearer("guess")], client="10.0.0.9")
    assert _request(lan, "/api/v1/datasets", [_bearer("guess")], client="10.0.0.9")[0] == 429
    assert _request(lan, "/api/v1/datasets", [_bearer(token)], client="10.0.0.9")[0] == 200


def test_refusals_cannot_flood_the_audit_log(tmp_path: Path, data: Path) -> None:
    app, security = _lan_app(tmp_path, data)
    long_path = "/api/" + "x" * 5000
    for _ in range(100):
        _request(app, long_path, [(b"origin", b"https://evil.example")], "POST", client="10.0.0.5")
    lines = security.audit.path.read_text(encoding="utf-8").splitlines()
    burst = load_settings(CONFIG).security.audit_refusal_limit.burst
    assert len(lines) == burst
    assert all(len(json.loads(line)["route"]) <= 200 for line in lines)


def test_a_revoked_device_loses_its_open_stream() -> None:
    """The live event stream polls request.is_disconnected; once the device is revoked the guarded
    receive reports a disconnect, so the stream ends instead of running on."""
    from veyltrace_gateway.auth import _revocable

    registry = DeviceRegistry(None)
    _, device = registry.add("phone", "device")
    security = type("S", (), {"devices": registry})()

    async def inner() -> dict[str, Any]:
        await asyncio.sleep(0)
        return {"type": "http.request", "body": b"", "more_body": False}

    guarded = _revocable(inner, security, device.device_id)  # type: ignore[arg-type]  # duck-typed Security

    async def once() -> Any:
        return await guarded()

    assert asyncio.run(once())["type"] == "http.request"
    registry.revoke(device.device_id)
    assert asyncio.run(once())["type"] == "http.disconnect"


def test_a_cli_revoke_is_seen_even_when_mtimes_do_not_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Coarse file-system timestamps: the device file names are part of the reload stamp."""
    from veyltrace_gateway import devices as devices_module

    monkeypatch.setattr(devices_module, "_mtime", lambda _path: 1)
    gateway = DeviceRegistry(tmp_path / "gateway")
    token, device = gateway.add("phone", "device")
    assert gateway.authenticate(token) is not None
    DeviceRegistry(tmp_path / "gateway").revoke(device.device_id)
    assert gateway.authenticate(token) is None


def test_audit_keeps_several_rotated_files_and_verifies_across_them(tmp_path: Path) -> None:
    path = tmp_path / "audit.log"
    log = AuditLog(path, max_mb=1)
    log._max = 200
    for n in range(30):
        log.write("auth_failed", client=f"10.0.0.{n}")
    rotated = sorted(p.name for p in tmp_path.glob("audit.*.log"))
    assert rotated == [f"audit.{n}.log" for n in range(1, 6)]
    assert verify(path)[0] == "ok"


# --- the default stays loopback-only (manager's check of #685 Phase 2) --------------------------


def test_committed_defaults_are_loopback_only_with_no_lan_listener(tmp_path: Path) -> None:
    """Mode a of the ADR: config/gateway.yaml as committed opens no listener off this machine and
    generates no certificate."""
    raw = _thaw(load_section_file("gateway", config_dir=CONFIG))
    assert is_loopback(raw["api"]["host"]) and raw["api"]["lan_port"] is None
    assert raw["api"]["public_url"] is None and raw["api"]["auth_required"] is False
    assert raw["api"]["tls_cert"] is None and raw["api"]["tls_key"] is None
    assert all(is_loopback(host.strip("[]")) for host in raw["api"]["allowed_hosts"])
    assert is_loopback(raw["live"]["otlp_host"]) and is_loopback(raw["mcp"]["http_host"])
    defaults = load_settings(CONFIG)
    assert lan_listener(defaults) is None and not auth_needed(defaults)
    plan = plan_listeners(defaults, tmp_path)
    assert (plan.lan, plan.lan_tls, plan.main_tls, plan.info, plan.created) == (None, None, None, None, False)
    assert not (tmp_path / "gateway" / "tls").exists()
    assert not (tmp_path / "gateway").exists()  # nothing written under the data root at all


def test_starting_with_no_flags_binds_only_loopback(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`python -m veyltrace_gateway` with no flags: one plain-HTTP loopback listener, no second
    socket, no certificate."""
    import socket

    import uvicorn

    seen: dict[str, Any] = {}
    binds: list[tuple[str, object]] = []
    real_create_server = socket.create_server

    def fake_run(app: Any, **kwargs: Any) -> None:
        seen.update(kwargs, app=app)

    def record_create_server(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        binds.append(("create_server", address))
        return real_create_server(address, *args, **kwargs)

    def refuse(name: str) -> Any:
        def bind(host: str, port: int) -> socket.socket:
            binds.append((name, (host, port)))
            raise AssertionError(f"{name}({host!r}, {port}) with the default config")

        return bind

    def refuse_two(*_args: Any) -> int:
        raise AssertionError("serve_two (a second listener) with the default config")

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.setattr(socket, "create_server", record_create_server)
    monkeypatch.setattr(cli, "_bind_api", refuse("_bind_api"))
    monkeypatch.setattr(cli, "_bind", refuse("_bind"))
    monkeypatch.setattr(cli, "serve_two", refuse_two)
    assert cli.main([]) == 0
    assert is_loopback(seen["host"]) and seen["host"] == "127.0.0.1" and seen["port"] == 8000
    assert "ssl_certfile" not in seen and "ssl_keyfile" not in seen  # plain HTTP, as in v1.0
    assert seen["proxy_headers"] is False
    assert all(is_loopback(str(address[0])) for _, address in cast(list[tuple[str, tuple[Any, ...]]], binds))
    assert binds == []  # the default opens no socket of its own: only uvicorn's loopback one
    assert not (data / "gateway" / "tls").exists()
    assert _request(seen["app"], "/api/v1/datasets")[0] == 200  # this machine, open as in v1.0


def test_audit_lines_name_devices_but_never_hold_codes_tokens_or_hash_prefixes(
    tmp_path: Path, data: Path
) -> None:
    """After a pairing claim, a wrong claim, a revoke and a refused token, the log carries
    device_id and nothing a secret can be recovered or matched from."""
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    shown = json.loads(_request(app, "/api/v1/pairing", method="POST")[2])["code"]
    canonical = cast(str, normalise_code(shown))
    # A wrong code one character away from the real one, so a log of "the code tried" would show.
    near = canonical[:-1] + ("A" if canonical[-1] != "A" else "B")
    wrong = _request(lan, "/api/v1/pairing/claim", method="POST", body={"code": near, "name": "x"},
                     client="10.0.0.3")  # fmt: skip
    assert wrong[0] == 401
    status, _, body = _request(lan, "/api/v1/pairing/claim", method="POST",
                               body={"code": shown, "name": "Pixel"}, client="10.0.0.4")  # fmt: skip
    assert status == 201
    claim = json.loads(body)
    token, device_id = claim["token"], claim["device"]["device_id"]
    assert _request(lan, "/api/v1/datasets", [_bearer(token)], client="10.0.0.4")[0] == 200
    assert _request(app, f"/api/v1/devices/{device_id}/revoke", method="POST")[0] == 200
    assert _request(lan, "/api/v1/datasets", [_bearer(token)], client="10.0.0.4")[0] == 401  # refused
    guess = "never-a-valid-token-0123456789abcdef"
    assert _request(lan, "/api/v1/datasets", [_bearer(guess)], client="10.0.0.5")[0] == 401

    log = cast(Path, security.audit.path).read_text(encoding="utf-8")
    lines = [json.loads(line) for line in log.splitlines()]
    by_event = {line["event"]: line for line in lines}
    expected = {"pairing_code_created", "pairing_refused", "pairing_claimed", "device_revoked", "auth_failed"}
    assert expected <= set(by_event)
    assert by_event["pairing_claimed"]["device_id"] == device_id
    assert by_event["device_revoked"]["device_id"] == device_id
    folded = log.lower()
    secrets = {
        "displayed code": shown, "canonical code": canonical, "wrong code": near,
        "wrong code displayed": f"{near[:5]}-{near[5:]}", "token": token, "refused guess": guess,
    }  # fmt: skip
    for label, value in secrets.items():
        assert value.lower() not in folded, label
    for label, value in (("token", token), ("refused guess", guess)):
        digest = token_sha256(value)
        assert digest[:8] not in folded, f"an 8-character prefix of the {label}'s SHA-256"  # covers 8+
    for label, value in (("code", canonical), ("wrong code", near)):
        digest = hashlib.sha256(f"veyltrace-pair:{value}".encode("ascii")).hexdigest()
        assert digest[:8] not in folded, f"an 8-character prefix of the {label}'s stored hash"
    assert verify(cast(Path, security.audit.path))[0] == "ok"


# --- regressions from the manager's security review of #685 (dd8b7467) --------------------------


def test_a_public_url_off_this_machine_turns_the_token_on_for_loopback(tmp_path: Path, data: Path) -> None:
    """A reverse proxy that rewrites Host to 127.0.0.1 (nginx's default proxy_pass) passes the Host
    allowlist; with public_url advertised off this machine, its clients must not be the local admin."""
    settings = _settings(public_url="https://gw.example.com")
    assert settings.allowed_hosts == ("127.0.0.1", "localhost", "[::1]")
    assert loopback_auth(settings) and auth_needed(settings)
    security = memory_security(settings)
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path / "runs", security=security)
    proxied = [(b"host", b"127.0.0.1:8000")]
    assert _request(app, "/api/v1/datasets", proxied)[0] == 401
    assert _request(app, "/api/v1/pairing", proxied, method="POST", body={"scope": "admin"})[0] == 401
    device_token, _ = security.devices.add("phone", "device")
    admin_token, _ = security.devices.add("laptop", "admin")
    assert _request(app, "/api/v1/devices", proxied)[0] == 401
    assert _request(app, "/api/v1/devices", [*proxied, _bearer(device_token)])[0] == 403
    assert _request(app, "/api/v1/devices", [*proxied, _bearer(admin_token)])[0] == 200

    local = _settings(public_url="http://127.0.0.1:8000")
    assert not loopback_auth(local) and not auth_needed(local)
    open_app = create_app(local, config_dir=CONFIG, runs=tmp_path / "runs")
    assert _request(open_app, "/api/v1/datasets", proxied)[0] == 200
    assert _request(open_app, "/api/v1/devices", proxied)[0] == 200  # the local user, as in v1.0


async def _stream_call(
    app: Any, path: str, headers: Headers, chunks: Any, client: str = "192.168.1.66"
) -> tuple[int, bytes, int]:
    """POST whose body comes from the iterator `chunks` (each `(bytes, more_body)`); returns the
    status, the response body and how many times the app called `receive`."""
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": headers, "client": (client, 50000), "server": ("192.168.1.5", 8443),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    reads = 0

    async def receive() -> dict[str, Any]:
        nonlocal reads
        reads += 1
        chunk, more = next(chunks)
        return {"type": "http.request", "body": chunk, "more_body": more}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], body, reads


def test_a_huge_claim_is_refused_from_its_content_length_without_reading_it(
    tmp_path: Path, data: Path
) -> None:
    app, _ = _lan_app(tmp_path, data)

    def never() -> Any:
        raise AssertionError("the body of an oversized claim was read")
        yield  # pragma: no cover  # makes this a generator

    headers = [JSON, (b"content-length", str(200 * 1024 * 1024).encode())]
    status, body, reads = asyncio.run(
        _stream_call(ListenerTag(app, "lan"), "/api/v1/pairing/claim", headers, never())
    )
    assert (status, reads) == (413, 0)
    assert json.loads(body)["error"]["code"] == "payload_too_large"


def test_a_streamed_claim_over_the_cap_is_413_and_not_read_further(tmp_path: Path, data: Path) -> None:
    app, _ = _lan_app(tmp_path, data)
    cap = load_settings(CONFIG).security.claim_body_max_bytes
    assert cap == 4096  # the committed default (a priori: a claim is two short strings)
    piece = b"x" * 1024
    margin = 2  # chunks past the first one over the cap before the test gives up

    def bounded() -> Any:
        # Bounded so that a missing or bypassed cap fails fast instead of reading forever
        # (review of c9dc12ce: with ClaimLimit removed, the old endless generator hung the run,
        # which has no pytest-timeout).
        for _ in range(cap // len(piece) + 1 + margin):
            yield piece, True
        raise AssertionError("the claim body was read past the cap")

    status, body, reads = asyncio.run(
        asyncio.wait_for(
            _stream_call(ListenerTag(app, "lan"), "/api/v1/pairing/claim", [JSON], bounded()),
            timeout=10,
        )
    )
    assert status == 413 and json.loads(body)["error"]["code"] == "payload_too_large"
    assert reads == cap // len(piece) + 1  # stopped at the first chunk past the cap


def test_a_claim_within_the_cap_still_pairs_when_streamed_in_pieces(tmp_path: Path, data: Path) -> None:
    app, _ = _lan_app(tmp_path, data)
    code = json.loads(_request(app, "/api/v1/pairing", method="POST")[2])["code"]
    raw = json.dumps({"code": code, "name": "Pixel"}).encode()
    pieces = iter([(raw[:7], True), (raw[7:], False)])
    status, body, _ = asyncio.run(
        _stream_call(ListenerTag(app, "lan"), "/api/v1/pairing/claim", [JSON], pieces)
    )
    assert status == 201 and json.loads(body)["device"]["name"] == "Pixel"


def test_malformed_claims_consume_the_claim_bucket(tmp_path: Path, data: Path) -> None:
    """422s used to be parsed before the bucket was taken and never counted (review of dd8b7467)."""
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    burst = load_settings(CONFIG).security.claim_limit.burst
    for _ in range(burst):
        assert (
            _request(lan, "/api/v1/pairing/claim", method="POST", body={"bogus": 1}, client="10.0.0.9")[0]
            == 422
        )
    wrong = {"code": "AAAAA-AAAAA", "name": "x"}
    status, headers, body = _request(
        lan, "/api/v1/pairing/claim", method="POST", body=wrong, client="10.0.0.9"
    )
    assert status == 429 and int(headers[b"retry-after"]) >= 1
    assert json.loads(body)["error"]["code"] == "rate_limited"
    lines = cast(Path, security.audit.path).read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["reason"] for line in lines if '"rate_limited"' in line] == ["claim"]


def test_rate_limited_lines_stay_within_the_refusal_budget(tmp_path: Path, data: Path) -> None:
    """Every refused write used to write its own rate_limited line, unthrottled."""
    sec = dataclasses.replace(
        load_settings(CONFIG).security,
        write_limit=RateLimit(per_min=1, burst=1),
        audit_refusal_limit=RateLimit(per_min=1, burst=3),
    )
    app, security = _lan_app(tmp_path, data, security=sec)
    codes = [
        _request(app, "/api/v1/live/snapshot", method="POST", body={}, client="127.0.0.1")[0]
        for _ in range(20)
    ]
    assert codes.count(429) == 19
    lines = cast(Path, security.audit.path).read_text(encoding="utf-8").splitlines()
    assert sum('"rate_limited"' in line for line in lines) == 3


def test_a_revoked_device_loses_its_run_event_stream(tmp_path: Path, data: Path) -> None:
    """/runs/{run_id}/events polled no disconnect, so a phone revoked mid-run kept the stream until
    the run finished (review of dd8b7467)."""
    from veyltrace_gateway.jobs import Job, JobRunner

    settings = _settings(lan_port=8443)
    security = disk_security(settings, data, LanInfo("https://192.168.1.5:8443", PIN))
    runner = JobRunner(tmp_path / "runs")
    rid = "0123456789abcdef"
    runner._jobs[rid] = Job(rid, "synth", "case", "off", state="running")  # never finishes
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path / "runs", jobs=runner, security=security)
    token, device = security.devices.add("phone", "device")
    path = f"/api/v1/runs/{rid}/events"
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": [_bearer(token)], "client": ("192.168.1.20", 50000),
        "server": ("192.168.1.5", 8443),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    first = [True]

    async def receive() -> dict[str, Any]:
        if first:
            first.clear()
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # the client never leaves on its own
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)
        if message["type"] == "http.response.start":
            assert message["status"] == 200
            security.devices.revoke(device.device_id)

    asyncio.run(asyncio.wait_for(ListenerTag(app, "lan")(scope, receive, send), timeout=10))
    assert sent[-1]["type"] == "http.response.body" and not sent[-1].get("more_body", False)


def test_a_revoke_whose_unlink_fails_keeps_the_device(
    tmp_path: Path, data: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The device used to leave memory before the unlink; a failed unlink then brought it back at
    the next reload with no audit line (review of dd8b7467)."""
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, device = _pair(app)
    real_unlink = Path.unlink

    def locked(self: Path, missing_ok: bool = False) -> None:
        if self.name == f"{device['device_id']}.json":
            raise PermissionError(13, "sharing violation", str(self))
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(PermissionError):
        DeviceRegistry(data / "gateway").revoke(device["device_id"])
    status, _, body = _request(app, f"/api/v1/devices/{device['device_id']}/revoke", method="POST")
    assert status == 500 and json.loads(body)["error"]["code"] == "revoke_failed"
    assert pair.main(["devices", "revoke", device["device_id"]], out=io.StringIO()) == 1
    assert "error: could not revoke" in capsys.readouterr().err
    assert security.devices.get(device["device_id"]) is not None
    assert _request(lan, "/api/v1/datasets", [_bearer(token)])[0] == 200  # still paired, as reported
    log = cast(Path, security.audit.path).read_text(encoding="utf-8")
    assert '"device_revoked"' not in log

    monkeypatch.setattr(Path, "unlink", real_unlink)
    assert _request(app, f"/api/v1/devices/{device['device_id']}/revoke", method="POST")[0] == 200
    assert _request(lan, "/api/v1/datasets", [_bearer(token)])[0] == 401


def test_a_non_ascii_computer_name_does_not_stop_the_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import socket

    monkeypatch.setattr(socket, "gethostname", lambda: "Büro-PC")  # what tls._names asks
    cert, _, created = ensure_certificate(tmp_path / "a")
    loaded = x509.load_pem_x509_certificate(cert.read_bytes())
    names = loaded.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert created and set(names.get_values_for_type(x509.DNSName)) == {"localhost", "xn--bro-pc-3ya"}
    monkeypatch.setattr(socket, "gethostname", lambda: "bad..name_")
    cert, _, created = ensure_certificate(tmp_path / "b")
    loaded = x509.load_pem_x509_certificate(cert.read_bytes())
    names = loaded.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert created and names.get_values_for_type(x509.DNSName) == ["localhost"]


def test_audit_keep_files_comes_from_the_config(tmp_path: Path) -> None:
    settings = load_settings(CONFIG).security
    assert (settings.audit_keep_files, settings.claim_body_max_bytes) == (5, 4096)
    for key in ("audit_keep_files", "claim_body_max_bytes"):
        for bad in (0, "5", None):
            changed = _thaw(load_section_file("gateway", config_dir=CONFIG))
            changed["security"][key] = bad
            with pytest.raises(ConfigError, match=key):
                settings_from(changed)
    path = tmp_path / "audit.log"
    log = AuditLog(path, max_mb=1, keep=2)
    log._max = 200
    for n in range(30):
        log.write("auth_failed", client=f"10.0.0.{n}")
    assert sorted(p.name for p in tmp_path.glob("audit.*.log")) == ["audit.1.log", "audit.2.log"]
    assert verify(path, keep=2)[0] == "ok"


def test_a_public_url_for_the_lan_listener_keeps_the_desktop_window_open(tmp_path: Path, data: Path) -> None:
    """Review of the #685 fix: with a LAN listener, public_url advertises that listener (a Tailscale
    address); the desktop's own loopback window must stay the local admin, or Engine > Pair a phone…
    locks it out. The LAN listener still needs the token."""
    settings = _settings(lan_port=8443, public_url="https://100.64.1.2:8443")
    assert not loopback_auth(settings) and auth_needed(settings)
    app, _ = _lan_app(tmp_path, data, public_url="https://100.64.1.2:8443")
    assert _request(app, "/api/v1/devices")[0] == 200
    assert _request(ListenerTag(app, "lan"), "/api/v1/datasets")[0] == 401


def test_the_qr_svg_is_a_standalone_document_an_img_can_decode() -> None:
    """Regression (#685 camera step): `svg_inline` left out the SVG namespace, so the Devices page's
    `<img src="data:image/svg+xml;...">` showed a broken image while the inline form looked fine."""
    import xml.etree.ElementTree as ET

    from veyltrace_gateway.pairing_routes import qr_svg

    root = ET.fromstring(qr_svg(pair_payload("https://192.168.1.5:8443", "ABCDE-FGHJK", PIN)))
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.get("width") and root.get("height")


# --- rename (#685 Phase 3, decision 8) -----------------------------------------------------------


def test_rename_rewrites_the_device_file_and_keeps_its_token(tmp_path: Path) -> None:
    gw = tmp_path / "gateway"
    gateway = DeviceRegistry(gw)  # the running gateway
    token, device = gateway.add("Pixel 8", "device")
    renamed = DeviceRegistry(gw).rename(device.device_id, "  Kitchen\ttablet\x00 ")  # the CLI
    assert renamed is not None
    before, after = renamed
    assert before.name == "Pixel 8" and after.name == "Kitchen tablet"
    assert dataclasses.replace(after, name=before.name) == before  # only the name changed
    body = json.loads((gw / "devices" / f"{device.device_id}.json").read_text(encoding="utf-8"))
    assert body["name"] == "Kitchen tablet" and body["token_sha256"] == token_sha256(token)
    assert sorted(p.name for p in (gw / "devices").iterdir()) == [f"{device.device_id}.json"]  # no .tmp
    seen = gateway.authenticate(token)  # reloads: the directory changed
    assert seen is not None and seen.name == "Kitchen tablet"
    assert [d.name for d, _ in gateway.devices()] == ["Kitchen tablet"]
    long = gateway.rename(device.device_id, "x" * 500)
    assert long is not None and long[1].name == "x" * 64


def test_rename_refuses_empty_names_unknown_ids_and_the_legacy_token(tmp_path: Path) -> None:
    store_token("old-token", token_path(tmp_path))
    registry = DeviceRegistry(tmp_path / "gateway")
    _, device = registry.add("Pixel", "device")
    with pytest.raises(ValueError):
        registry.rename(device.device_id, " \n\x00 ")
    assert registry.rename("0000000000000000", "x") is None
    assert registry.rename("../etc/passwd", "x") is None
    legacy = registry.authenticate("old-token")
    assert legacy is not None
    with pytest.raises(NotRenamable):
        registry.rename(legacy.device_id, "Old phone")
    assert DeviceRegistry(tmp_path / "gateway").get(device.device_id) == device  # untouched


def test_a_rename_never_brings_back_a_device_revoked_meanwhile(tmp_path: Path) -> None:
    """The gateway's memory still lists the device when the CLI deletes its file; the rename
    reads the file again under the lock and must not write it back."""
    gw = tmp_path / "gateway"
    gateway = DeviceRegistry(gw)
    token, device = gateway.add("Pixel", "device")
    (gw / "devices" / f"{device.device_id}.json").unlink()  # a revoke between reload and write
    gateway._stamp = gateway._current_stamp()  # as if the gateway had not noticed yet
    assert gateway.rename(device.device_id, "Renamed") is None
    assert not (gw / "devices" / f"{device.device_id}.json").exists()
    assert gateway.authenticate(token) is None


def test_rename_route_is_admin_only_cleans_the_name_and_is_audited(tmp_path: Path, data: Path) -> None:
    app, security = _lan_app(tmp_path, data)
    lan = ListenerTag(app, "lan")
    token, device = _pair(app, "Pixel 8")
    path = f"/api/v1/devices/{device['device_id']}/rename"
    # A device token may not rename, not even itself.
    assert _request(lan, path, [_bearer(token)], "POST", {"name": "Mine"})[0] == 403
    status, _, body = _request(app, path, method="POST", body={"name": " Kitchen\n tablet "})
    renamed = json.loads(body)
    assert status == 200 and renamed["name"] == "Kitchen tablet"
    assert renamed["device_id"] == device["device_id"] and renamed["last_seen_at"] is not None
    assert not renamed["current"]  # the loopback admin is not a device
    listed = json.loads(_request(app, "/api/v1/devices")[2])
    assert [d["name"] for d in listed["items"]] == ["Kitchen tablet"]
    assert _request(lan, "/api/v1/datasets", [_bearer(token)])[0] == 200  # the token still works
    stored = json.loads((data / "gateway" / "devices" / f"{device['device_id']}.json").read_text("utf-8"))
    assert stored["name"] == "Kitchen tablet"
    missing = _request(app, "/api/v1/devices/0000000000000000/rename", method="POST", body={"name": "x"})
    assert missing[0] == 404 and json.loads(missing[2])["error"]["code"] == "device_not_found"
    blank = _request(app, path, method="POST", body={"name": "  \t "})
    assert blank[0] == 422 and json.loads(blank[2])["error"]["code"] == "invalid_request"
    assert _request(app, path, method="POST", body={"name": ""})[0] == 422
    assert _request(app, path, method="POST", body={"name": "Kitchen tablet"})[0] == 200  # unchanged
    log = cast(Path, security.audit.path).read_text(encoding="utf-8")
    lines = [json.loads(line) for line in log.splitlines() if '"device_renamed"' in line]
    assert len(lines) == 1  # the unchanged name wrote nothing
    assert lines[0]["device_id"] == device["device_id"]
    assert lines[0]["old_name"] == "Pixel 8" and lines[0]["device_name"] == "Kitchen tablet"
    assert lines[0]["client"] == "127.0.0.1"
    assert token not in log and token_sha256(token)[:8] not in log
    assert verify(cast(Path, security.audit.path))[0] == "ok"


def test_rename_route_refuses_the_legacy_token(tmp_path: Path, data: Path) -> None:
    store_token("old-token", token_path(data))
    app, _ = _lan_app(tmp_path, data)
    listed = json.loads(_request(app, "/api/v1/devices")[2])["items"]
    legacy = next(d for d in listed if d["legacy"])
    status, _, body = _request(
        app, f"/api/v1/devices/{legacy['device_id']}/rename", method="POST", body={"name": "Old phone"}
    )
    assert status == 409 and json.loads(body)["error"]["code"] == "device_not_renamable"


def test_devices_cli_renames_and_audits(data: Path, capsys: pytest.CaptureFixture[str]) -> None:
    registry = DeviceRegistry(data / "gateway")
    token, device = registry.add("Pixel", "device")
    out = io.StringIO()
    assert pair.main(["devices", "rename", device.device_id, "Moto", "g35", "5G"], out=out) == 0
    assert out.getvalue() == f"Renamed Pixel ({device.device_id}) to Moto g35 5G.\n"
    seen = registry.get(device.device_id)
    assert seen is not None and seen.name == "Moto g35 5G"
    assert pair.main(["devices", "rename", "0000000000000000", "x"], out=io.StringIO()) == 1
    assert pair.main(["devices", "rename", device.device_id], out=io.StringIO()) == 2
    assert pair.main(["devices", "rename"], out=io.StringIO()) == 2
    assert "needs a device id and a name" in capsys.readouterr().err
    log = (data / "gateway" / "audit.log").read_text(encoding="utf-8")
    line = json.loads(log.splitlines()[-1])
    assert line["event"] == "device_renamed" and line["client"] == "cli"
    assert line["old_name"] == "Pixel" and line["device_name"] == "Moto g35 5G"
    assert token not in log
