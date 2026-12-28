"""
Consistent API error schema.

Every error response from the API has the shape::

    {"error": "<machine_slug>", "detail": "<human readable message>", "code": <http status>}

Validation failures additionally include ``"errors": [{"field": ..., "message": ...}]``.
The frontend can show ``detail`` directly and branch on ``error``.

A 500 never carries exception text (it can reveal paths, settings or internals): the
response says something went wrong and gives a ``reference``; the original message is
logged under that reference (ARCH-8).
"""

import secrets
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend.config import logger

ERROR_SLUGS = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    502: "bad_gateway",
    503: "unavailable",
    504: "timeout",
    507: "insufficient_storage",
}


GENERIC_500 = "Something went wrong on the server. The details are in the server log under this reference."


class ShownServerError(StarletteHTTPException):
    """A server-side failure whose message is meant for the user (e.g. why a VM didn't start).
    Unlike other 500s, its detail is returned as written. Never put raw exception text in it."""

    expose = True

    def __init__(self, detail: str, status_code: int = 500, error: str | None = None):
        super().__init__(status_code=status_code, detail=detail)
        self.error = error


class ApiError(StarletteHTTPException):
    """An HTTP error with its own slug, so the interface can say the real cause in every language
    instead of a sentence picked by the status code (NUX-1)."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        error: str,
        text: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ):
        super().__init__(status_code=status_code, detail=detail)
        self.error = error
        self.text = text  # said(...): the sentence's key and values, for the reader's language
        self.body_extra = extra  # more fields of the error body (the VM page reads text_key and params)


def _hide_internal(status: int, detail: str, extra: dict[str, Any], shown: bool = False) -> str:
    """500s: log the original message under a reference and return a generic one."""
    if status != 500 or shown:
        return detail
    ref = extra.setdefault("reference", secrets.token_hex(4))
    if detail and detail not in (GENERIC_500, "Internal server error."):
        logger.error("[API] 500 (reference %s): %s", ref, detail)
    return GENERIC_500


def said(key: str, **params: Any) -> dict[str, Any]:
    """How a sentence for a person was made, to send beside its English form as `text`: the page
    then shows it in the reader's language (frontend/src/server-text.js). The key is srv.<key> in
    the locale files. A value {"weekdays": [0-6]} is written out as day names by the page."""
    return {"msg_key": f"srv.{key}", "params": params}


class SaidText(str):
    """A sentence for a person that is still a plain str, and also says how it was made
    (`text`, from said), so an answer that is a sentence can be shown in the reader's language."""

    text: dict[str, Any]

    def __new__(cls, sentence: str, key: str, **params: Any) -> "SaidText":
        obj = super().__new__(cls, sentence)
        obj.text = said(key, **params)
        return obj


class SaidError(ValueError):
    """A refusal for a person, raised in a service: its English sentence and how it was made
    (said), so the route can answer in the reader's language."""

    def __init__(self, sentence: str, key: str, **params: Any):
        super().__init__(sentence)
        self.text = said(key, **params)


def error_body(status: int, detail: str, error: str | None = None, shown: bool = False, **extra: Any) -> dict[str, Any]:
    detail = _hide_internal(status, detail, extra, shown)
    body = {"error": error or ERROR_SLUGS.get(status, "error"), "detail": detail, "code": status}
    body.update(extra)
    return body


def error_response(
    status: int,
    detail: str,
    error: str | None = None,
    headers: dict[str, str] | None = None,
    shown: bool = False,
    **extra: Any,
) -> JSONResponse:
    return JSONResponse(status_code=status, content=error_body(status, detail, error, shown, **extra), headers=headers)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else "Request failed."
    shown = bool(getattr(exc, "expose", False))
    text = getattr(exc, "text", None)
    extra = {"text": text} if text else {}
    extra.update(getattr(exc, "body_extra", None) or {})
    return error_response(
        exc.status_code,
        detail,
        error=getattr(exc, "error", None),
        headers=getattr(exc, "headers", None),
        shown=shown,
        **extra,
    )


def _format_loc(loc) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path")]
    return ".".join(parts) or "body"


# The virtual machine pages show an error as one sentence (VM trial, 9 Dec): a copy named "Office PC 2"
# was refused with pydantic's own words ("String should match pattern ..."). Their 422s say a rule in
# words when the check has one (a ValueError such as vm_names.NameRefused), else which value it was.
_PLAIN_PATHS = ("/api/vms",)


def _plain_refusal(raw: dict[str, Any], field: str) -> tuple[str, dict[str, Any]]:
    err = (raw.get("ctx") or {}).get("error")
    if raw.get("type") == "value_error" and isinstance(err, ValueError) and str(err).strip():
        key = str(getattr(err, "text_key", "") or "")
        if key:
            return str(err).strip(), {"msg_key": key if key.startswith("srv.") else f"srv.{key}", "params": {}}
        return str(err).strip(), said("vm_bad_value", field=field)
    return f"Kiboto can't use the value given for “{field}”.", said("vm_bad_value", field=field)


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    raw_errors = list(exc.errors())
    errors = [{"field": _format_loc(e.get("loc", ())), "message": e.get("msg", "Invalid value")} for e in raw_errors]
    first = errors[0] if errors else {"field": "body", "message": "Invalid request"}
    if raw_errors and request.url.path.startswith(_PLAIN_PATHS):
        detail, text = _plain_refusal(raw_errors[0], first["field"])
        return error_response(422, detail, errors=errors, text=text)
    detail = f"Invalid {first['field']}: {first['message']}"
    return error_response(422, detail, errors=errors)


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    ref = secrets.token_hex(4)
    logger.exception(f"Unhandled error on {request.method} {request.url.path} (reference {ref}): {exc}")
    return error_response(500, GENERIC_500, reference=ref)


async def root_service_down_handler(request: Request, exc: Exception) -> JSONResponse:
    """Kiboto OS with its root service down (door.RootServiceDown): a plain sentence, 503."""
    return error_response(503, str(exc), error="root_service_down", shown=True, text=getattr(exc, "text", None))


def data_key_text(sentence: str) -> dict[str, Any] | None:
    """How to say in the reader's language why this machine can't open its data key; None for other words."""
    from backend import machine_key

    key = {machine_key.CHIP_WAITS: "data_key_waits", machine_key.LOCKED: "data_key_locked"}.get(sentence)
    return said(key) if key else None


async def data_key_handler(request: Request, exc: Exception) -> JSONResponse:
    """Kib's chats and the search index while this machine can't open its data key: why, 503. Any other
    fault with a data key (a container's own setting) names files and stays an unhandled error."""
    text = data_key_text(str(exc))
    if text is None:
        return await unhandled_exception_handler(request, exc)
    return error_response(503, str(exc), error="data_key", shown=True, text=text)


def register_error_handlers(app) -> None:
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
    from backend.door import RootServiceDown

    app.add_exception_handler(RootServiceDown, root_service_down_handler)
    from backend.db_crypto import DataKeyError

    app.add_exception_handler(DataKeyError, data_key_handler)
    from backend.confirmations import ConfirmationRequired, confirmation_required_handler

    app.add_exception_handler(ConfirmationRequired, confirmation_required_handler)
