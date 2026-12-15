"""Consistent error schema; internal exceptions are never exposed."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from integration_core import IntegrationError, get_correlation_id
from integration_core.errors import ErrorCategory
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("eip.errors")


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | list | None = None) -> None:
        self.status, self.code, self.message, self.details = status, code, message, details


def not_found(what: str = "Resource") -> APIError:
    return APIError(404, "not_found", f"{what} not found")


def forbidden(msg: str = "You do not have permission to perform this action") -> APIError:
    return APIError(403, "forbidden", msg)


def conflict(msg: str) -> APIError:
    return APIError(409, "conflict", msg)


def bad_request(msg: str, details: dict | list | None = None) -> APIError:
    return APIError(422, "invalid_request", msg, details)


def _body(code: str, message: str, details: object = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details, "correlation_id": get_correlation_id()}}


_INTEGRATION_STATUS = {
    ErrorCategory.CONFIGURATION: 422, ErrorCategory.SECURITY: 422, ErrorCategory.VALIDATION: 422,
    ErrorCategory.MAPPING: 422, ErrorCategory.AUTHENTICATION: 502, ErrorCategory.AUTHORIZATION: 403,
    ErrorCategory.RATE_LIMITED: 503, ErrorCategory.TRANSIENT: 502, ErrorCategory.TIMEOUT: 504,
    ErrorCategory.TARGET_REJECTED: 502,
}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def _api(_: Request, exc: APIError) -> JSONResponse:
        return JSONResponse(_body(exc.code, exc.message, exc.details), status_code=exc.status)

    @app.exception_handler(IntegrationError)
    async def _integration(_: Request, exc: IntegrationError) -> JSONResponse:
        status = _INTEGRATION_STATUS.get(exc.category, 500)
        msg = exc.safe_message if status != 500 else "Internal error"
        return JSONResponse(_body(f"integration_{exc.category.value}", msg), status_code=status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"path": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()[:20]]
        return JSONResponse(_body("invalid_request", "Request validation failed", details), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(_body("http_error", str(exc.detail)), status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(DBAPIError)
    async def _db(request: Request, exc: DBAPIError) -> JSONResponse:
        # SQLSTATE class 22 = "data exception": the database refused a value the client sent (for example a NUL
        # character, or a number out of range). That is the client's input, not a server fault.
        code = getattr(exc.orig, "sqlstate", None) or getattr(getattr(exc.orig, "__cause__", None), "sqlstate", None)
        if isinstance(code, str) and code.startswith("22"):
            return JSONResponse(_body("invalid_request", "The request contains characters or values that are not allowed"),
                                status_code=422)
        return await _unhandled(request, exc)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("Unhandled error", extra={"fields": {"exc_type": type(exc).__name__}})
        return JSONResponse(_body("internal_error", "An internal error occurred"), status_code=500)
