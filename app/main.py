from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import oci_service, services
from .database import initialize, read_connection
from .schemas import (
    AccountCredentialImport,
    AccountImport,
    AccountUpdate,
    PreviewRequest,
    ScanRequest,
    SyncRequest,
)
from .settings import settings


logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    if settings.auth_mode == "token" and len(settings.api_token) < 16:
        logger.warning("APP_API_TOKEN is missing or shorter than 16 characters; protected API is disabled")
    elif settings.auth_mode not in {"token", "cloudflare_access"}:
        logger.warning("APP_AUTH_MODE is unsupported; protected API is disabled")
    yield


app = FastAPI(
    title="OCI Manager",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def prevent_stale_web_assets(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def require_auth(
    authorization: Annotated[str | None, Header()] = None,
    cf_access_authenticated_user_email: Annotated[
        str | None, Header(alias="Cf-Access-Authenticated-User-Email")
    ] = None,
) -> None:
    if settings.auth_mode == "cloudflare_access":
        if not cf_access_authenticated_user_email:
            raise services.AppError(
                "AUTH_REQUIRED", "A valid Cloudflare Access session is required.", 401
            )
        return
    if settings.auth_mode != "token":
        raise services.AppError("AUTH_NOT_CONFIGURED", "API authentication is not configured.", 503)
    if len(settings.api_token) < 16:
        raise services.AppError("AUTH_NOT_CONFIGURED", "API authentication is not configured.", 503)
    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        raise services.AppError("AUTH_REQUIRED", "A Bearer token is required.", 401)
    provided = authorization[len(prefix) :]
    if not hmac.compare_digest(provided, settings.api_token):
        raise services.AppError("AUTH_INVALID", "The Bearer token is invalid.", 401)


Protected = Annotated[None, Depends(require_auth)]


@app.exception_handler(services.AppError)
async def app_error_handler(request: Request, exc: services.AppError) -> JSONResponse:
    request_id = request.headers.get("x-request-id")
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": str(exc), "request_id": request_id}},
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled request error", extra={"path": request.url.path})
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "The request could not be completed.",
                "request_id": request.headers.get("x-request-id"),
            }
        },
    )


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> JSONResponse:
    try:
        with read_connection() as connection:
            connection.execute("SELECT 1").fetchone()
        return JSONResponse({"status": "ok", "database": "ok"})
    except Exception:
        return JSONResponse({"status": "unhealthy", "database": "unavailable"}, status_code=503)


@app.get("/api/v1/auth-mode")
def auth_mode() -> dict[str, str]:
    return {"mode": settings.auth_mode}


@app.get("/api/v1/profiles")
def profiles(_: Protected) -> dict[str, object]:
    return {"items": oci_service.list_profiles()}


@app.get("/api/v1/accounts")
def accounts(_: Protected) -> dict[str, object]:
    return {"items": services.list_accounts()}


@app.post("/api/v1/accounts/import", status_code=201)
def import_account(payload: AccountImport, _: Protected) -> dict[str, object]:
    return {"account": services.import_account(payload.profile_name, payload.display_name)}


@app.post("/api/v1/accounts/from-credentials", status_code=201)
def import_account_credentials(
    payload: AccountCredentialImport, _: Protected
) -> dict[str, object]:
    return {
        "account": services.import_account_credentials(
            payload.profile_name,
            payload.display_name,
            payload.config_text,
            payload.private_key_pem,
        )
    }


@app.get("/api/v1/accounts/credentials/export")
def export_all_account_credentials(_: Protected) -> Response:
    return Response(
        content=services.export_all_account_credentials(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="oci-accounts.zip"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.patch("/api/v1/accounts/{account_id}")
def update_account(account_id: str, payload: AccountUpdate, _: Protected) -> dict[str, object]:
    return {
        "account": services.update_account(
            account_id, payload.display_name, payload.enabled, payload.is_default
        )
    }


@app.delete("/api/v1/accounts/{account_id}", status_code=204)
def delete_account(account_id: str, _: Protected) -> None:
    services.delete_account(account_id)


@app.get("/api/v1/accounts/{account_id}/credentials/export")
def export_account_credentials(account_id: str, _: Protected) -> Response:
    profile_name, bundle = services.export_account_credentials(account_id)
    return Response(
        content=bundle,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="oci-{profile_name}.zip"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/api/v1/accounts/{account_id}/connection-test")
def test_account(account_id: str, _: Protected) -> dict[str, object]:
    return services.connection_test(account_id)


@app.post("/api/v1/scans", status_code=201)
def scan(payload: ScanRequest, _: Protected) -> dict[str, object]:
    return {"run": services.start_scan_run(payload.account_ids)}


@app.get("/api/v1/scan-runs/{run_id}")
def scan_run(run_id: str, _: Protected) -> dict[str, object]:
    return {"run": services.get_scan_run(run_id)}


@app.get("/api/v1/scans/{scan_id}")
def scan_result(scan_id: str, _: Protected) -> dict[str, object]:
    return {"scan": services.get_scan(scan_id)}


@app.get("/api/v1/differences")
def differences(
    _: Protected,
    target_account_id: str | None = Query(default=None),
) -> dict[str, object]:
    return {"items": services.differences(target_account_id)}


@app.post("/api/v1/sync-previews", status_code=201)
def create_preview(payload: PreviewRequest, _: Protected) -> dict[str, object]:
    return {"preview": services.create_preview(payload.difference_ids)}


@app.post("/api/v1/sync-jobs", status_code=201)
def run_sync(payload: SyncRequest, _: Protected) -> dict[str, object]:
    return {"job": services.run_sync(payload.preview_id)}


@app.get("/api/v1/sync-jobs/{job_id}")
def sync_job(job_id: str, _: Protected) -> dict[str, object]:
    return {"job": services.get_sync_job(job_id)}


@app.get("/api/v1/costs/current")
def costs(
    _: Protected,
    refresh: bool = Query(default=False),
) -> dict[str, object]:
    return {"items": services.refresh_costs() if refresh else services.list_costs()}
