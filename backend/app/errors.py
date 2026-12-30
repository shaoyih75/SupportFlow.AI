"""One error shape for every failure: {"error": {"code", "message", "details", "request_id"}}."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    headers: dict[str, str] | None = None

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class UnauthorizedError(AppError):
    """401: no trusted identity yet (missing, invalid or expired token). The client should log in."""

    status_code = 401
    code = "UNAUTHORIZED"
    headers = {"WWW-Authenticate": "Bearer"}  # tells the client which auth scheme to use


class ForbiddenError(AppError):
    """403: identity is known, but it may not enter this workspace or do this action."""

    status_code = 403
    code = "FORBIDDEN"


class BadRequestError(AppError):
    """400: the request is well-formed JSON but asks for something we refuse (e.g. a .exe upload)."""

    status_code = 400

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ConflictError(AppError):
    status_code = 409

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class NotFoundError(AppError):
    status_code = 404

    def __init__(self, resource: str):
        super().__init__(f"{resource.capitalize()} not found")
        self.code = f"{resource.upper()}_NOT_FOUND"


class RateLimitedError(AppError):
    """429: the caller is over its quota. Retry-After says when the window ends."""

    status_code = 429
    code = "RATE_LIMITED"

    def __init__(self, retry_after: int):
        super().__init__(f"Too many requests. Try again in {retry_after} seconds.")
        self.headers = {"Retry-After": str(retry_after)}


class ServiceUnavailableError(AppError):
    """503: something this request cannot do without is down. Not the caller's fault."""

    status_code = 503

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _error(request: Request, status_code: int, code: str, message: str, details=None, headers=None) -> JSONResponse:
    body = {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status_code, content={"error": body}, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return _error(request, exc.status_code, exc.code, exc.message, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        details = [
            # loc looks like ("body", "subject") or ("query", "page"); keep the field name
            {"field": ".".join(str(p) for p in err["loc"][1:]) or str(err["loc"][0]), "message": err["msg"]}
            for err in exc.errors()
        ]
        return _error(request, 422, "VALIDATION_ERROR", "Request validation failed", details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        return _error(request, exc.status_code, f"HTTP_{exc.status_code}", str(exc.detail))

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception):
        # Never leak internals to the client; the request_id lets us find it in logs.
        return _error(request, 500, "INTERNAL_ERROR", "Unexpected server error")
