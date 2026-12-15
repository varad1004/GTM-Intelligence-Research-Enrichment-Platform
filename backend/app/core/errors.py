"""Structured API exceptions and global FastAPI error handlers."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ErrorDetail(BaseModel):
    """Consistent machine- and human-readable error payload."""

    code: str
    category: str
    message: str
    details: Optional[Any] = None


class ErrorResponse(BaseModel):
    """Top-level error envelope returned for all 4xx/5xx responses."""

    error: ErrorDetail


class AppError(Exception):
    """Base application error carrying HTTP status and structured metadata."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        category: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.category = category
        self.message = message
        self.details = details


class NotFoundError(AppError):
    """Raised when a requested resource ID does not exist."""

    def __init__(self, resource: str, resource_id: str) -> None:
        super().__init__(
            status_code=404,
            code="resource_not_found",
            category="not_found",
            message=f"{resource} '{resource_id}' was not found.",
            details={"resource": resource, "id": resource_id},
        )


class ValidationAppError(AppError):
    """Raised for domain validation failures (empty inputs, bounds, bad IDs)."""

    def __init__(self, message: str, *, code: str = "validation_error", details: Any = None) -> None:
        super().__init__(
            status_code=400,
            code=code,
            category="validation",
            message=message,
            details=details,
        )


class UnsupportedOperationError(AppError):
    """Raised when a requested tool or enrichment operation is not allowlisted."""

    def __init__(self, operation: str, allowed: list[str]) -> None:
        super().__init__(
            status_code=400,
            code="unsupported_operation",
            category="unsupported",
            message=f"Operation '{operation}' is not supported. Allowed operations: {', '.join(allowed)}.",
            details={"operation": operation, "allowed_operations": allowed},
        )


class ConflictError(AppError):
    """Raised for invalid state transitions or conflicting confirmation state."""

    def __init__(self, message: str, *, code: str = "state_conflict", details: Any = None) -> None:
        super().__init__(
            status_code=409,
            code=code,
            category="conflict",
            message=message,
            details=details,
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach structured exception handlers without exposing stack traces or secrets."""

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        payload = ErrorResponse(
            error=ErrorDetail(
                code=exc.code,
                category=exc.category,
                message=exc.message,
                details=exc.details,
            )
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        sanitized = [
            {
                "loc": [str(part) for part in err.get("loc", [])],
                "msg": str(err.get("msg", "Invalid input")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        payload = ErrorResponse(
            error=ErrorDetail(
                code="invalid_request_payload",
                category="validation",
                message="Request validation failed.",
                details=sanitized,
            )
        )
        return JSONResponse(status_code=422, content=payload.model_dump())

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_: Request, exc: HTTPException) -> JSONResponse:
        payload = ErrorResponse(
            error=ErrorDetail(
                code=f"http_{exc.status_code}",
                category="http_error",
                message=str(exc.detail) if exc.detail else "Request could not be processed.",
            )
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
        payload = ErrorResponse(
            error=ErrorDetail(
                code="internal_server_error",
                category="internal",
                message="An unexpected internal error occurred.",
            )
        )
        return JSONResponse(status_code=500, content=payload.model_dump())
