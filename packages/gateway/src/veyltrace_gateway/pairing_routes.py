"""Pairing and device routes (06 §3.2, §3.6; ADR 20261204-ak-connections-and-security).

- `POST /pairing` (admin): a one-time code, its QR code and where devices should connect.
- `POST /pairing/claim` (no token; the code is the credential): the new device's token, once.
- `GET /devices` (admin): every paired device, never a token or a hash.
- `POST /devices/{device_id}/revoke` (admin): forget a device; its token fails on its next request.
- `POST /devices/{device_id}/rename` (admin): give a device another name in the list; audited with
  the names before and after (#685, Phase 3).

Admin is decided by the guards (`guard.Security.is_admin`). Answers that carry a code or a token are
sent with `Cache-Control: no-store`. Codes and tokens are never logged; the audit log records only
that a code was created or claimed and by which address and device.
"""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import io
import json
import math
from typing import Final

import segno
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from veyltrace_gateway.api_models import (
    DeviceInfo,
    DeviceList,
    DeviceRenameRequest,
    ErrorBody,
    PairingClaim,
    PairingClaimRequest,
    PairingCode,
    PairingRequest,
)
from veyltrace_gateway.devices import Device, NotRenamable, iso
from veyltrace_gateway.errors import ApiError
from veyltrace_gateway.guard import Security, client_address

__all__ = ["PAIR_VERSION", "pair_payload", "pairing_router", "qr_svg"]

#: Version of the QR payload; v1 carried the token itself (06 §3.6, v1.0), v2 a one-time code.
PAIR_VERSION: Final = 2
_NO_STORE: Final = {"Cache-Control": "no-store"}
#: QR modules per side of the quiet zone and pixels per module (a priori: readable on a laptop
#: screen from a phone held at arm's length).
_QR_SCALE: Final = 6
#: The claim's body cap (`auth.ClaimLimit`) answers 413 in the error envelope.
_CLAIM_ERRORS: Final[dict[int | str, dict[str, object]]] = {413: {"model": ErrorBody}}


def pair_payload(url: str, code: str, fingerprint: str | None) -> str:
    """The QR code's text: compact JSON with sorted keys; `fp` only when there is a pin."""
    body: dict[str, object] = {"code": code, "url": url, "veyltrace_pair": PAIR_VERSION}
    if fingerprint is not None:
        body["fp"] = fingerprint
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def qr_svg(payload: str) -> str:
    """A standalone SVG document of the QR code, dark on light whatever the page theme (scanners
    need it). It carries the SVG namespace: the console shows it as an `<img>` data URI, where an
    SVG without `xmlns` does not decode (segno's `svg_inline` leaves it out; #685 camera step)."""
    buffer = io.BytesIO()
    segno.make(payload, error="m").save(
        buffer, kind="svg", xmldecl=False, svgns=True, scale=_QR_SCALE, dark="#000", light="#fff"
    )
    return buffer.getvalue().decode("utf-8")


def device_info(device: Device, last_seen: str | None, current: Device | None) -> DeviceInfo:
    return DeviceInfo(
        device_id=device.device_id,
        name=device.name,
        scope=device.scope,
        created_at=device.created_at,
        last_seen_at=last_seen,
        legacy=device.legacy,
        current=current is not None and current.device_id == device.device_id,
    )


def _origin(request: Request) -> str:
    """The origin this request reached, for a pairing on a loopback-only gateway (adb reverse)."""
    return f"{request.url.scheme}://{request.url.netloc}"


def pairing_router(security: Security) -> APIRouter:
    router = APIRouter()

    def require_admin(request: Request) -> None:
        if not security.is_admin(request.scope):
            raise ApiError(403, "admin_required", "only an admin device may pair or revoke devices (06 §3.6)")

    @router.post("/pairing", response_model=PairingCode, status_code=201)
    def post_pairing(http: Request, request: PairingRequest | None = None) -> JSONResponse:
        require_admin(http)
        scope = request.scope if request is not None else "device"
        code, expires = security.codes.create(scope)
        lan = security.lan
        url = lan.url if lan is not None else _origin(http)
        fingerprint = lan.fingerprint if lan is not None else None
        payload = pair_payload(url, code, fingerprint)
        now = security.codes.now()
        who = security.device(http.scope)
        security.audit.write(
            "pairing_code_created", client=client_address(http.scope), listener=security.listener(http.scope),
            scope=scope, device_id=who.device_id if who else None,
        )  # fmt: skip
        body = PairingCode(
            code=code,
            url=url,
            fingerprint=fingerprint,
            scope=scope,
            expires_at=iso(expires),
            expires_in_s=max(0, math.floor(expires - now)),
            payload=payload,
            qr_svg=qr_svg(payload),
            reachable_off_machine=lan is not None,
        )
        return JSONResponse(body.model_dump(), status_code=201, headers=_NO_STORE)

    @router.post("/pairing/claim", response_model=PairingClaim, status_code=201, responses=_CLAIM_ERRORS)
    def post_claim(http: Request, request: PairingClaimRequest) -> JSONResponse:
        # The address's claim bucket was taken, and the body size capped, before the body was read
        # (`auth.ClaimLimit`), so this handler takes no bucket of its own.
        address = client_address(http.scope)
        listener = security.listener(http.scope)
        result = security.codes.claim(request.code)
        if result.outcome != "ok" or result.scope is None:
            security.audit_refusal("pairing_refused", address, listener=listener, outcome=result.outcome)
            if result.outcome == "cancelled":
                security.audit.write("pairing_cancelled", client=address, listener=listener,
                                     reason="too_many_wrong_codes")  # fmt: skip
            raise ApiError(401, "pairing_refused", "this pairing code is wrong, expired or already used")
        token, device = security.devices.add(request.name, result.scope)
        security.audit.write(
            "pairing_claimed", client=address, listener=listener, device_id=device.device_id,
            device_name=device.name, scope=device.scope,
        )  # fmt: skip
        body = PairingClaim(token=token, device=device_info(device, None, device))
        return JSONResponse(body.model_dump(), status_code=201, headers=_NO_STORE)

    @router.get("/devices", response_model=DeviceList)
    def get_devices(http: Request) -> DeviceList:
        require_admin(http)
        current = security.device(http.scope)
        items = [device_info(d, seen, current) for d, seen in security.devices.devices()]
        lan = security.lan
        return DeviceList(
            items=items,
            pairing_url=lan.url if lan is not None else None,
            fingerprint=lan.fingerprint if lan is not None else None,
        )

    @router.post("/devices/{device_id}/revoke", response_model=DeviceInfo)
    def post_revoke(http: Request, device_id: str) -> DeviceInfo:
        require_admin(http)
        current = security.device(http.scope)
        try:
            device = security.devices.revoke(device_id)
        except OSError as exc:  # the device file could not be deleted: it stays paired
            raise ApiError(
                500, "revoke_failed",
                f"the device is still paired: its file could not be deleted ({type(exc).__name__}); "
                "try again",
            ) from exc  # fmt: skip
        if device is None:
            raise ApiError(404, "device_not_found", "no paired device has this id")
        security.audit.write(
            "device_revoked", client=client_address(http.scope), listener=security.listener(http.scope),
            device_id=device.device_id, device_name=device.name,
            reason="self" if current is not None and current.device_id == device.device_id else "admin",
        )  # fmt: skip
        return device_info(device, None, current)

    @router.post("/devices/{device_id}/rename", response_model=DeviceInfo)
    def post_rename(http: Request, device_id: str, request: DeviceRenameRequest) -> DeviceInfo:
        require_admin(http)
        current = security.device(http.scope)
        try:
            renamed = security.devices.rename(device_id, request.name)
        except NotRenamable:
            raise ApiError(
                409, "device_not_renamable",
                "the token paired before v1.1 has no name of its own; pair that device again to name it",
            ) from None  # fmt: skip
        except ValueError as exc:
            raise ApiError(422, "invalid_request", f"name: {exc}") from None
        except OSError as exc:  # the device file could not be written: the old name stays
            raise ApiError(
                500, "rename_failed",
                "the device keeps its old name: its file could not be written "
                f"({type(exc).__name__}); try again",
            ) from exc  # fmt: skip
        if renamed is None:
            raise ApiError(404, "device_not_found", "no paired device has this id")
        before, after = renamed
        if before.name != after.name:
            security.audit.write(
                "device_renamed", client=client_address(http.scope), listener=security.listener(http.scope),
                device_id=after.device_id, device_name=after.name, old_name=before.name,
            )  # fmt: skip
        seen = next((s for d, s in security.devices.devices() if d.device_id == after.device_id), None)
        return device_info(after, seen, current)

    return router
