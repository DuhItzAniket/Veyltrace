"""06 §3.6: the bearer token, the Host-header allowlist, the TLS keys, the LAN-bind rule and the
pairing command. Requests go through ASGI in-process (no socket, no HTTP client).
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from veyltrace_core import cli as core_cli
from veyltrace_core.config import DATA_ENV, load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.testing import repo_root
from veyltrace_gateway import __main__ as cli
from veyltrace_gateway import pair
from veyltrace_gateway.app import create_app
from veyltrace_gateway.auth import load_token_sha256, resolve_token, store_token, token_path, token_sha256
from veyltrace_gateway.settings import GatewaySettings, auth_needed, load_settings, settings_from

CONFIG = repo_root() / "config"
TOKEN = "correct-horse-battery-staple-0123456789abcd"
VITE = "http://127.0.0.1:5173"
Headers = list[tuple[bytes, bytes]]


def _settings(**changes: Any) -> GatewaySettings:
    return dataclasses.replace(
        load_settings(CONFIG), **{"console_dist": None, "health_probe": False, **changes}
    )


async def _call(app: Any, method: str, path: str, headers: Headers) -> tuple[int, dict[bytes, bytes], bytes]:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8101),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    received: list[bool] = []

    async def receive() -> dict[str, Any]:
        if not received:  # the request body once, then no disconnect until the response is done
            received.append(True)
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # FileResponse listens for a disconnect; it cancels this wait
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], dict(start["headers"]), body


def _request(
    app: Any, path: str, headers: Headers | None = None, method: str = "GET"
) -> tuple[int, dict[bytes, bytes], bytes]:
    return asyncio.run(_call(app, method, path, headers or []))


def _bearer(token: str = TOKEN) -> tuple[bytes, bytes]:
    return (b"authorization", f"Bearer {token}".encode())


@pytest.fixture
def lan_app(tmp_path: Path) -> Any:
    return create_app(
        _settings(host="0.0.0.0"), config_dir=CONFIG, runs=tmp_path, token_sha256=token_sha256(TOKEN)
    )


# --- settings ---------------------------------------------------------------------------------


def test_default_settings_keep_auth_off_on_loopback() -> None:
    settings = load_settings(CONFIG)
    assert settings.console_dist == "console/dist" and not settings.auth_required
    assert settings.allowed_hosts == ("127.0.0.1", "localhost", "[::1]")
    assert (settings.tls_cert, settings.tls_key) == (None, None)
    assert not auth_needed(settings)
    assert auth_needed(dataclasses.replace(settings, auth_required=True))
    assert auth_needed(dataclasses.replace(settings, host="0.0.0.0"))


def _thaw(node: Any) -> Any:
    if isinstance(node, Mapping):
        return {k: _thaw(v) for k, v in cast(Mapping[str, Any], node).items()}
    if isinstance(node, list | tuple):
        return [_thaw(v) for v in cast(list[Any], node)]
    return node


def _body() -> dict[str, Any]:
    """config/gateway.yaml as a plain, editable dict."""
    return cast(dict[str, Any], _thaw(load_section_file("gateway", config_dir=CONFIG)))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("allowed_hosts", []),
        ("allowed_hosts", ["LocalHost"]),
        ("allowed_hosts", ["127.0.0.1:8000"]),
        ("allowed_hosts", ["[::1]:8000"]),
        ("auth_required", "yes"),
        ("console_dist", ""),
        ("console_dist", 3),
        ("tls_cert", "cert.pem"),  # without tls_key
    ],
)
def test_bad_security_settings_are_config_errors(key: str, value: object) -> None:
    body = _body()
    body["api"][key] = value
    with pytest.raises(ConfigError, match=key.split("_", maxsplit=1)[0]):
        settings_from(body)


def test_settings_accept_tls_pair_and_null_console() -> None:
    body = _body()
    body["api"].update(tls_cert="tls/cert.pem", tls_key="tls/key.pem", console_dist=None)
    settings = settings_from(body)
    assert (settings.tls_cert, settings.tls_key, settings.console_dist) == (
        "tls/cert.pem",
        "tls/key.pem",
        None,
    )


# --- bearer token -----------------------------------------------------------------------------


def test_health_is_exempt_and_other_routes_need_the_token(lan_app: Any) -> None:
    assert _request(lan_app, "/api/v1/health")[0] == 200
    status, headers, body = _request(lan_app, "/api/v1/datasets")
    assert status == 401
    assert json.loads(body) == {
        "error": {"code": "unauthorized", "message": "missing or wrong bearer token (06 §3.6)"}
    }
    assert headers[b"www-authenticate"].startswith(b"Bearer")
    assert _request(lan_app, "/api/v1/datasets", [_bearer("wrong")])[0] == 401
    assert _request(lan_app, "/api/v1/datasets", [(b"authorization", TOKEN.encode())])[0] == 401
    assert _request(lan_app, "/api/v1/datasets", [_bearer()])[0] == 200
    assert _request(lan_app, "/api/v1/datasets", [(b"authorization", f"bearer {TOKEN}".encode())])[0] == 200


def test_unknown_api_routes_and_posts_are_guarded_too(lan_app: Any) -> None:
    assert _request(lan_app, "/api/v1/nothing")[0] == 401
    assert _request(lan_app, "/api/v1/runs", method="POST")[0] == 401
    assert _request(lan_app, "/api/v1/health/")[0] == 401  # only the exact health path is exempt


def test_cors_preflight_allows_the_authorization_header(lan_app: Any) -> None:
    preflight = [
        (b"origin", VITE.encode()),
        (b"access-control-request-method", b"GET"),
        (b"access-control-request-headers", b"authorization"),
    ]
    status, headers, _ = _request(lan_app, "/api/v1/datasets", preflight, "OPTIONS")
    assert status == 200
    assert b"authorization" in headers[b"access-control-allow-headers"].lower()
    refused = _request(lan_app, "/api/v1/datasets", [(b"origin", VITE.encode())])[1]
    assert refused.get(b"access-control-allow-origin") == VITE.encode()  # a 401 the browser can read


def test_cors_preflight_allows_last_event_id(lan_app: Any) -> None:
    """The console's /live/events fetch sends Last-Event-ID, which is not CORS-safelisted."""
    preflight = [
        (b"origin", b"tauri://localhost"),
        (b"access-control-request-method", b"GET"),
        (b"access-control-request-headers", b"authorization,last-event-id"),
    ]
    status, headers, _ = _request(lan_app, "/api/v1/live/events", preflight, "OPTIONS")
    assert status == 200
    allowed = headers[b"access-control-allow-headers"].lower()
    assert b"last-event-id" in allowed and b"authorization" in allowed


def test_openapi_schema_needs_the_token_when_auth_is_on(lan_app: Any) -> None:
    """Final review of #679: /openapi.json sits outside /api, so the prefix rule alone missed it."""
    assert _request(lan_app, "/openapi.json")[0] == 401
    assert _request(lan_app, "/openapi.json", [_bearer()])[0] == 200


TAURI = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}


def test_tauri_origins_are_allowed_only_while_the_token_is_on(tmp_path: Path, lan_app: Any) -> None:
    """Final review of #679: every Tauri 2 app shares these origins, so an open loopback gateway
    must not let another installed Tauri app read runs or start them."""
    settings = load_settings(CONFIG)
    assert set(settings.app_origins) >= TAURI and not TAURI & set(settings.cors_origins)
    preflight = [(b"origin", b"tauri://localhost"), (b"access-control-request-method", b"GET")]
    open_app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    assert (
        b"access-control-allow-origin" not in _request(open_app, "/api/v1/datasets", preflight, "OPTIONS")[1]
    )
    lan = _request(lan_app, "/api/v1/datasets", preflight, "OPTIONS")[1]
    assert lan[b"access-control-allow-origin"] == b"tauri://localhost"


HOST = (b"host", b"127.0.0.1:8000")


@pytest.mark.parametrize(
    ("headers", "refused"),
    [
        ([HOST, (b"origin", b"https://evil.example")], True),
        ([HOST, (b"origin", b"null")], True),
        ([HOST, (b"origin", b"tauri://localhost")], True),  # app origins need the token
        ([HOST, (b"sec-fetch-site", b"cross-site")], True),
        ([HOST, (b"origin", b"http://127.0.0.1:8000")], False),  # the served console
        ([HOST, (b"origin", VITE.encode())], False),
        ([HOST], False),  # curl, the CLI
        ([HOST, (b"sec-fetch-site", b"same-origin")], False),
    ],
)
def test_cross_site_posts_are_refused_on_an_open_gateway(
    tmp_path: Path, headers: Headers, refused: bool
) -> None:
    """Final review of #679 (CSRF): a page on any site could POST /live/diagnose, /live/snapshot or
    /runs/{id}/replay as a no-cors simple request; CORS only hides the answer."""
    app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    for path in ("/api/v1/live/diagnose", "/api/v1/live/snapshot", "/api/v1/runs/0123456789abcdef/replay"):
        status, _, body = _request(app, path, [*headers, (b"content-type", b"text/plain")], "POST")
        assert (status == 403 and b"cross_origin" in body) is refused, (path, status, body)
    assert _request(app, "/api/v1/datasets", headers)[0] == 200  # reads stay CORS's job


def test_loopback_without_auth_needs_no_token(tmp_path: Path) -> None:
    app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    assert _request(app, "/api/v1/datasets")[0] == 200


@pytest.mark.parametrize("changes", [{"host": "0.0.0.0"}, {"auth_required": True}])
def test_app_refuses_to_serve_unauthenticated_when_auth_is_needed(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(ConfigError, match="bearer token"):
        create_app(_settings(**changes), config_dir=CONFIG, runs=tmp_path)


def test_loopback_with_auth_required_checks_the_token(tmp_path: Path) -> None:
    app = create_app(
        _settings(auth_required=True), config_dir=CONFIG, runs=tmp_path, token_sha256=token_sha256(TOKEN)
    )
    assert _request(app, "/api/v1/datasets")[0] == 401
    assert _request(app, "/api/v1/datasets", [_bearer()])[0] == 200


# --- token file -------------------------------------------------------------------------------


def test_only_the_hash_is_stored_and_pairing_rotates(tmp_path: Path) -> None:
    path = tmp_path / "gateway" / "token.sha256"
    assert load_token_sha256(path) is None
    store_token(TOKEN, path)
    stored = path.read_bytes()
    assert stored == (token_sha256(TOKEN) + "\n").encode() and TOKEN.encode() not in stored
    assert load_token_sha256(path) == token_sha256(TOKEN)
    store_token("another", path)
    assert load_token_sha256(path) == token_sha256("another")
    assert sorted(p.name for p in path.parent.iterdir()) == ["token.sha256"]  # no temp file left


def test_malformed_token_file_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "token.sha256"
    path.write_bytes(b"not a hash\n")
    with pytest.raises(ConfigError, match="pair"):
        load_token_sha256(path)


def test_resolve_token_rules(tmp_path: Path) -> None:
    path = tmp_path / "token.sha256"
    assert resolve_token(_settings(), path) is None
    with pytest.raises(ConfigError, match="not loopback"):
        resolve_token(_settings(host="192.168.1.5"), path)
    with pytest.raises(ConfigError, match="auth_required"):
        resolve_token(_settings(auth_required=True), path)
    store_token(TOKEN, path)
    assert resolve_token(_settings(host="192.168.1.5"), path) == token_sha256(TOKEN)
    assert resolve_token(_settings(), path) is None  # loopback stays open unless auth_required


def test_token_path_is_under_the_data_root(tmp_path: Path) -> None:
    assert token_path(tmp_path) == tmp_path / "gateway" / "token.sha256"


# --- Host-header allowlist --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "status"),
    [
        (b"127.0.0.1:8101", 200),
        (b"localhost:8101", 200),
        (b"LOCALHOST", 200),
        (b"[::1]:8101", 200),
        (b"evil.example:8101", 400),
        (b"127.0.0.1.evil.example", 400),
        (b"192.168.1.5:8101", 400),
    ],
)
def test_loopback_bind_checks_the_host_header(tmp_path: Path, host: bytes, status: int) -> None:
    app = create_app(_settings(), config_dir=CONFIG, runs=tmp_path)
    got, _, body = _request(app, "/api/v1/health", [(b"host", host)])
    assert got == status
    if status == 400:
        assert json.loads(body)["error"]["code"] == "invalid_host"


def test_request_without_host_header_passes(tmp_path: Path) -> None:
    assert _request(create_app(_settings(), config_dir=CONFIG, runs=tmp_path), "/api/v1/health")[0] == 200


def test_lan_bind_does_not_check_the_host_header(lan_app: Any) -> None:
    assert _request(lan_app, "/api/v1/health", [(b"host", b"veyltrace.tailnet.ts.net")])[0] == 200


def test_extra_allowed_host_for_a_proxy(tmp_path: Path) -> None:
    settings = _settings(allowed_hosts=("127.0.0.1", "box.tailnet.ts.net"))
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path, token_sha256=token_sha256(TOKEN))
    assert _request(app, "/api/v1/health", [(b"host", b"box.tailnet.ts.net")])[0] == 200
    assert _request(app, "/api/v1/health", [(b"host", b"localhost:1")])[0] == 400


FORWARDED = ("127.0.0.1", "localhost", "[::1]", "box.tail1234.ts.net")


def test_a_forwarded_host_name_turns_the_token_on(tmp_path: Path) -> None:
    """Regression: on loopback behind `tailscale serve` or a same-host proxy, adding the forwarded
    name to api.allowed_hosts made the whole API reachable off the machine with no token."""
    settings = _settings(allowed_hosts=FORWARDED, auth_required=False)
    assert auth_needed(settings)
    assert not auth_needed(_settings(allowed_hosts=("127.0.0.1", "localhost", "[::1]", "127.0.0.2")))
    with pytest.raises(ConfigError, match="bearer token"):
        create_app(settings, config_dir=CONFIG, runs=tmp_path)
    with pytest.raises(ConfigError, match="allowed_hosts"):
        resolve_token(settings, tmp_path / "token.sha256")
    app = create_app(settings, config_dir=CONFIG, runs=tmp_path, token_sha256=token_sha256(TOKEN))
    host = (b"host", b"box.tail1234.ts.net")
    assert _request(app, "/api/v1/datasets", [host])[0] == 401
    assert _request(app, "/api/v1/runs", [host], method="POST")[0] == 401
    assert _request(app, "/api/v1/datasets", [host, _bearer()])[0] == 200
    assert _request(app, "/api/v1/health", [host])[0] == 200  # still exempt


# --- CLI: LAN bind, TLS, thread pins -----------------------------------------------------------


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    monkeypatch.setenv(DATA_ENV, str(root))
    monkeypatch.chdir(repo_root())
    return root


def test_allow_lan_without_a_token_exits_4(data_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--host", "0.0.0.0", "--port", "8101", "--allow-lan"]) == ConfigError.exit_code == 4
    err = capsys.readouterr().err
    assert "pair" in err and str(token_path(data_root)) in err


def _capture_uvicorn(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    import uvicorn

    seen: dict[str, Any] = {}

    def fake_run(app: Any, **kwargs: Any) -> None:
        seen.update(kwargs, app=app)

    monkeypatch.setattr(uvicorn, "run", fake_run)
    return seen


def test_allow_lan_with_a_token_serves_with_auth(
    data_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store_token(TOKEN, token_path(data_root))
    seen = _capture_uvicorn(monkeypatch)
    assert cli.main(["--host", "0.0.0.0", "--port", "8101", "--allow-lan"]) == 0
    assert (seen["host"], seen["port"]) == ("0.0.0.0", 8101) and "ssl_certfile" not in seen
    assert seen["timeout_graceful_shutdown"] == cli.SHUTDOWN_GRACE_S  # so the job runner is closed
    assert "plain HTTP" in capsys.readouterr().err
    assert _request(seen["app"], "/api/v1/datasets")[0] == 401
    assert _request(seen["app"], "/api/v1/datasets", [_bearer()])[0] == 200


def test_tls_keys_are_passed_to_uvicorn(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (data_root / "tls").mkdir(parents=True)
    for name in ("cert.pem", "key.pem"):
        (data_root / "tls" / name).write_bytes(b"pem\n")
    settings = dataclasses.replace(load_settings(CONFIG), tls_cert="tls/cert.pem", tls_key="tls/key.pem")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    seen = _capture_uvicorn(monkeypatch)
    assert cli.main(["--port", "8101"]) == 0
    assert seen["ssl_certfile"] == str(data_root / "tls" / "cert.pem")
    assert seen["ssl_keyfile"] == str(data_root / "tls" / "key.pem")


def test_missing_tls_file_exits_4(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = dataclasses.replace(load_settings(CONFIG), tls_cert="tls/cert.pem", tls_key="tls/key.pem")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["--port", "8101"]) == ConfigError.exit_code


def test_console_dist_flag_overrides_the_config(
    data_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_bytes(b"<!doctype html><title>from flag</title>\n")
    seen = _capture_uvicorn(monkeypatch)
    assert cli.main(["--port", "8101", "--console-dist", str(dist)]) == 0
    assert b"from flag" in _request(seen["app"], "/")[2]


@pytest.mark.parametrize("module", ["veyltrace_gateway.__main__", "veyltrace_gateway.worker"])
def test_gateway_entries_pin_blas_threads(module: str) -> None:
    """The gateway and its analysis worker (#685), which runs every job, pin as core's CLI does."""
    env = {k: v for k, v in os.environ.items() if k not in cli.THREAD_ENV}
    env["MKL_NUM_THREADS"] = "3"  # an explicit value wins (setdefault)
    code = f"import os, {module} as m; print([os.environ[v] for v in m.THREAD_ENV])"
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "['1', '1', '3']"
    assert importlib.import_module(module).THREAD_ENV == core_cli.THREAD_ENV


# --- pairing ----------------------------------------------------------------------------------


def test_pair_json_mints_and_stores_the_token(data_root: Path) -> None:
    out = io.StringIO()
    assert pair.main(["--json", "--url", "https://box.tailnet.ts.net"], out=out) == 0
    line = json.loads(out.getvalue())
    token = line["token"]
    assert len(token) >= 43 and line["url"] == "https://box.tailnet.ts.net"
    assert load_token_sha256(token_path(data_root)) == token_sha256(token)
    assert json.loads(line["pair"]) == {
        "token": token,
        "url": "https://box.tailnet.ts.net",
        "veyltrace_pair": 1,
    }
    assert "?" not in line["url"] and "token=" not in line["pair"]  # never in a URL query


def test_pair_prints_url_token_and_qr(data_root: Path) -> None:
    out = io.StringIO()
    assert pair.main(["--url", "http://192.168.1.5:8101/"], out=out) == 0
    text = out.getvalue()
    stored = load_token_sha256(token_path(data_root))
    token = next(line.split()[-1] for line in text.splitlines() if line.strip().startswith("Token:"))
    assert token_sha256(token) == stored
    assert "URL:   http://192.168.1.5:8101\n" in text
    assert "▀" in text or "█" in text  # the compact terminal QR code's block glyphs
    first = token
    assert pair.main(["--no-qr", "--url", "http://192.168.1.5:8101"], out=io.StringIO()) == 0
    assert load_token_sha256(token_path(data_root)) != token_sha256(first)  # pairing rotates


def test_pair_through_the_module_entry(data_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["pair", "--json", "--url", "http://10.0.0.2:8101"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == "http://10.0.0.2:8101"
    assert load_token_sha256(token_path(data_root)) is not None


def test_pair_refuses_a_non_http_url(data_root: Path) -> None:
    assert pair.main(["--url", "ftp://x"], out=io.StringIO()) == 2
    assert load_token_sha256(token_path(data_root)) is None


def test_pair_warns_about_a_loopback_url(data_root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert pair.main(["--json"]) == 0  # default api.host is loopback: a phone cannot use it
    captured = capsys.readouterr()
    assert json.loads(captured.out)["url"] == "http://127.0.0.1:8000"
    assert "loopback" in captured.err and "--url" in captured.err and "--host" in captured.err
    assert pair.main(["--json", "--url", "https://box.tail1234.ts.net"]) == 0
    # No warning; not `err == ""`, because a health-probe thread of an earlier test may log to
    # stderr while this one runs (seen once in the #679 final review).
    assert "loopback" not in capsys.readouterr().err
    assert pair.loopback_warning("http://[::1]:8101") is not None
    assert pair.loopback_warning("http://192.168.1.5:8101") is None


def test_gateway_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pair, "lan_address", lambda: "192.168.1.5")
    assert pair.gateway_url(_settings(host="0.0.0.0", port=8101)) == "http://192.168.1.5:8101"
    assert pair.gateway_url(_settings(host="::", port=8101)) == "http://192.168.1.5:8101"
    assert pair.gateway_url(_settings(host="::1", port=8101)) == "http://[::1]:8101"
    assert pair.gateway_url(_settings(host="box.lan", port=1)) == "http://box.lan:1"
    tls = _settings(host="10.0.0.2", port=8101, tls_cert="c.pem", tls_key="k.pem")
    assert pair.gateway_url(tls) == "https://10.0.0.2:8101"


# --- the built console, same origin ----------------------------------------------------------


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_bytes(b"<!doctype html><title>console</title>\n")
    (root / "assets" / "index-abc123.js").write_bytes(b"export {};\n")
    (root / "assets" / "index-abc123.css").write_bytes(b"body{}\n")
    (tmp_path / "secret.txt").write_bytes(b"outside dist\n")
    return root


def _console(tmp_path: Path, dist: Path | None, **changes: Any) -> Any:
    settings = _settings(console_dist=str(dist) if dist is not None else None, **changes)
    token = token_sha256(TOKEN) if changes.get("host", "127.0.0.1") != "127.0.0.1" else None
    return create_app(settings, config_dir=CONFIG, runs=tmp_path / "runs", token_sha256=token)


def test_console_index_and_spa_fallback(tmp_path: Path, dist: Path) -> None:
    app = _console(tmp_path, dist)
    for path in ("/", "/index.html", "/runs/0123456789abcdef", "/live", "/assets"):
        status, headers, body = _request(app, path)
        assert (status, body) == (200, (dist / "index.html").read_bytes()), path
        assert headers[b"content-type"].startswith(b"text/html")
        assert headers[b"cache-control"] == b"no-cache"


def test_console_assets_have_fixed_types_and_long_cache(tmp_path: Path, dist: Path) -> None:
    app = _console(tmp_path, dist)
    status, headers, body = _request(app, "/assets/index-abc123.js")
    assert (status, body) == (200, b"export {};\n")
    assert headers[b"content-type"] == b"text/javascript; charset=utf-8"  # never the registry's text/plain
    assert b"immutable" in headers[b"cache-control"]
    assert _request(app, "/assets/index-abc123.css")[1][b"content-type"] == b"text/css; charset=utf-8"
    assert _request(app, "/assets/index-abc123.js", method="HEAD")[0] == 200


@pytest.mark.parametrize(
    "path",
    ["/assets/missing.js", "/favicon.ico", "/../secret.txt", "/assets/../../secret.txt", "/C:/x", "/a\\b"],
)
def test_console_missing_or_escaping_paths_are_404(tmp_path: Path, dist: Path, path: str) -> None:
    status, _, body = _request(_console(tmp_path, dist), path)
    assert status == 404 and b"outside dist" not in body


def test_api_routes_keep_their_json_errors(tmp_path: Path, dist: Path) -> None:
    app = _console(tmp_path, dist)
    assert _request(app, "/api/v1/health")[0] == 200
    status, _, body = _request(app, "/api/v1/nothing")
    assert status == 404 and json.loads(body)["error"]["code"] == "not_found"
    status, _, body = _request(app, "/", method="POST")  # not a console request: the API answers
    assert status in (404, 405) and "error" in json.loads(body)


def test_console_needs_no_token_but_the_api_does(tmp_path: Path, dist: Path) -> None:
    app = _console(tmp_path, dist, host="0.0.0.0")
    assert _request(app, "/runs/0123456789abcdef")[0] == 200
    assert _request(app, "/api/v1/datasets")[0] == 401


def test_missing_dist_serves_a_build_hint_not_a_crash(tmp_path: Path) -> None:
    app = _console(tmp_path, tmp_path / "not-built")
    status, headers, body = _request(app, "/runs/x")
    assert status == 404 and headers[b"content-type"].startswith(b"text/html")
    assert b"Console not built" in body and b"pnpm -C console build" in body
    assert str(tmp_path).encode() in body  # the configured value, here an absolute path
    assert _request(app, "/api/v1/health")[0] == 200


def test_relative_dist_is_under_the_repo_root() -> None:
    from veyltrace_gateway.app import console_dist_path

    settings = load_settings(CONFIG)
    assert console_dist_path(settings, CONFIG) == repo_root() / "console" / "dist"
    assert console_dist_path(dataclasses.replace(settings, console_dist=None), CONFIG) is None


def test_null_dist_serves_no_console(tmp_path: Path) -> None:
    status, _, body = _request(_console(tmp_path, None), "/")
    assert status == 404 and json.loads(body)["error"]["code"] == "not_found"
