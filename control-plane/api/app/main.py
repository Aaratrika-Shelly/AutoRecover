"""FastAPI application factory, unified error handlers, and Mangum Lambda handler."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings
from app.exceptions import ApiError
from app.middleware.request_context import (
    RequestContextMiddleware,
    configure_logger,
    extract_request_id,
)
from app.models.common import ErrorDetail, ErrorEnvelope
from app.repositories.base import (
    EvaluationRunRepository,
    IncidentRepository,
    RecoveryActionRepository,
    RoutingConfigRepository,
)
from app.repositories.dynamodb import create_dynamodb_repositories
from app.routes import control_plane, incidents, recovery_actions

_HTTP_STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "STATE_CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_SERVER_ERROR",
    503: "SERVICE_UNAVAILABLE",
}


def _request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str) and existing:
        return existing
    return extract_request_id(request)


def _error_response(
    *,
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    req_id = _request_id(request)
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=message,
            request_id=req_id,
            details=details or {},
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(),
        headers={"X-Request-ID": req_id},
    )


def create_app(
    *,
    settings: Settings | None = None,
    incident_repository: IncidentRepository | None = None,
    action_repository: RecoveryActionRepository | None = None,
    routing_repository: RoutingConfigRepository | None = None,
    evaluation_repository: EvaluationRunRepository | None = None,
    dynamodb_resource: Any | None = None,
    dynamodb_client: Any | None = None,
    lambda_client: Any | None = None,
) -> FastAPI:
    """Create and configure the Control-Plane Incident Management FastAPI application."""
    resolved_settings = settings or Settings.from_env()
    logger = configure_logger(resolved_settings.log_level)

    if (
        incident_repository is None
        or action_repository is None
        or routing_repository is None
        or evaluation_repository is None
    ):
        (
            default_inc_repo,
            default_act_repo,
            default_routing_repo,
            default_eval_repo,
        ) = create_dynamodb_repositories(
            resolved_settings,
            dynamodb_resource=dynamodb_resource,
        )
        incident_repository = incident_repository or default_inc_repo
        action_repository = action_repository or default_act_repo
        routing_repository = routing_repository or default_routing_repo
        evaluation_repository = evaluation_repository or default_eval_repo

    application = FastAPI(
        title="AutoRecover Incident Management API",
        version="1.0.0",
        description=(
            "Dashboard-facing and operator Control-Plane API for service health, "
            "dependency topology, routing state, incidents, audit timelines, "
            "recovery actions, metrics, and simulations."
        ),
    )
    application.state.settings = resolved_settings
    application.state.incident_repository = incident_repository
    application.state.action_repository = action_repository
    application.state.routing_repository = routing_repository
    application.state.evaluation_repository = evaluation_repository
    application.state.dynamodb_resource = dynamodb_resource
    application.state.dynamodb_client = dynamodb_client
    application.state.lambda_client = lambda_client

    application.add_middleware(RequestContextMiddleware, logger=logger)

    @application.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return _error_response(
            request=request,
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
            }
            for err in exc.errors()
        ]
        return _error_response(
            request=request,
            status_code=422,
            code="VALIDATION_ERROR",
            message="Request validation failed",
            details={"errors": sanitized_errors},
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _HTTP_STATUS_CODES.get(exc.status_code, "INTERNAL_SERVER_ERROR")
        message = str(exc.detail) if isinstance(exc.detail, str) else "Request failed"
        return _error_response(
            request=request,
            status_code=exc.status_code,
            code=code,
            message=message,
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled control-plane API exception",
            extra={
                "structured_fields": {
                    "request_id": _request_id(request),
                    "method": request.method,
                    "path": request.url.path,
                    "error_code": "INTERNAL_SERVER_ERROR",
                }
            },
        )
        return _error_response(
            request=request,
            status_code=500,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected error occurred",
        )

    application.include_router(control_plane.router)
    application.include_router(incidents.router)
    application.include_router(recovery_actions.router)
    return application


_APP_INSTANCE: FastAPI | None = None
_MANGUM_HANDLER: Mangum | None = None


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lazy AWS Lambda entrypoint via Mangum (avoids AWS init on module import)."""
    global _APP_INSTANCE, _MANGUM_HANDLER
    if _MANGUM_HANDLER is None:
        _APP_INSTANCE = create_app()
        _MANGUM_HANDLER = Mangum(_APP_INSTANCE, lifespan="off")
    return _MANGUM_HANDLER(event, context)
