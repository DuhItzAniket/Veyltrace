"""Serve the built console (`console/dist`) on the API's own origin, with an SPA fallback (06 §3.6).

Why same origin: the web console, the desktop app and a LAN client then share one code path with
no CORS, and the console finds the API at `/api/v1` with no build-time setting.

- GET and HEAD outside `/api` (and the API docs paths) are answered here; everything else goes
  to the API app, so unknown API routes keep the JSON 404 envelope and POSTs keep their 404/405.
- A file under the dist directory is served as is; a path whose last segment has no extension
  (a BrowserRouter route such as `/runs/<id>`) gets `index.html`; a missing asset is 404.
- A path that escapes the directory (`..`, an absolute segment, a backslash) is 404.
- Content types come from a fixed table, not `mimetypes`: on Windows the registry can map `.js`
  to `text/plain`, and the browser then refuses the module script.
- When the directory or its `index.html` is missing, a short HTML page says how to build it; the
  gateway still starts and the API still works.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Final

from starlette.responses import FileResponse, HTMLResponse, Response

from veyltrace_gateway.auth import ASGIApp, Receive, Scope, Send

__all__ = ["MISSING_PAGE", "ConsoleStatic"]

_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".map": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".txt": "text/plain; charset=utf-8",
    ".wasm": "application/wasm",
    ".webmanifest": "application/manifest+json",
}
_OCTET: Final = "application/octet-stream"
#: Vite writes content-hashed names under assets/, so they never change once served.
_IMMUTABLE: Final = "public, max-age=31536000, immutable"
_REVALIDATE: Final = "no-cache"
_INDEX: Final = "index.html"
MISSING_PAGE: Final = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Veyltrace console not built</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="font-family: system-ui, sans-serif; max-width: 40rem; margin: 3rem auto; padding: 0 1rem">
<h1>Console not built</h1>
<p>The gateway is running and the API answers at <code>/api/v1</code>, but there is no built
console at <code>{where}</code>.</p>
<p>Build it with <code>pnpm -C console install</code> and <code>pnpm -C console build</code>,
or point <code>api.console_dist</code> in <code>config/gateway.yaml</code> (or
<code>--console-dist</code>) at a built copy.</p>
</body></html>
"""


class ConsoleStatic:
    """ASGI wrapper: console files for browser GETs, the API app for everything else."""

    def __init__(self, app: ASGIApp, *, dist: Path, label: str, passthrough: tuple[str, ...]) -> None:
        self._app = app
        self._dist = dist.resolve()
        self._label = label  # the configured path, shown on the 404 page instead of an absolute one
        self._passthrough = passthrough

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in ("GET", "HEAD") or self._is_api(scope):
            await self._app(scope, receive, send)
            return
        await self.response(str(scope.get("path", "/")))(scope, receive, send)

    def _is_api(self, scope: Scope) -> bool:
        path = str(scope.get("path", ""))
        return any(path == p or path.startswith(p + "/") for p in self._passthrough)

    def response(self, path: str) -> Response:
        index = self._dist / _INDEX
        if not index.is_file():
            body = MISSING_PAGE.format(where=_escape(self._label))
            return HTMLResponse(body, status_code=404, headers={"cache-control": _REVALIDATE})
        target = self._resolve(path)
        if target is not None and target.is_file():
            return self._file(target)
        last = PurePosixPath(path).name
        if target is not None and "." not in last:
            return self._file(index)  # a client-side route: the SPA decides what to show
        return Response("not found\n", status_code=404, media_type="text/plain")

    def _resolve(self, path: str) -> Path | None:
        """The file under dist for a URL path, or None if it would escape the directory."""
        text = path  # ASGI paths are already percent-decoded
        if "\\" in text or "\0" in text:
            return None
        parts = [p for p in text.split("/") if p]
        if any(p in (".", "..") or ":" in p for p in parts):
            return None
        candidate = self._dist.joinpath(*parts).resolve() if parts else self._dist / _INDEX
        if candidate != self._dist and not candidate.is_relative_to(self._dist):
            return None
        return candidate if candidate != self._dist else self._dist / _INDEX

    def _file(self, target: Path) -> FileResponse:
        rel = target.relative_to(self._dist).as_posix()
        cache = _IMMUTABLE if rel.startswith("assets/") else _REVALIDATE
        media = _TYPES.get(target.suffix.lower(), _OCTET)
        return FileResponse(target, media_type=media, headers={"cache-control": cache})


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
