from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, APIKeyHeader
from datetime import datetime
import logging
from contextlib import asynccontextmanager

from shared.config import get_settings
from shared.schemas import ErrorResponse
from api.live_routes import router as live_router
from api.routes import router
from api.auth_routes import router as auth_router
from api.apikey_routes import router as apikey_router
from api.admin_routes import router as admin_router
from api.admin_users_routes import router as admin_users_router
from api.image_routes import router as image_router
from api.face_routes import router as face_router
from api.datalake_routes import router as datalake_router, job_router as datalake_job_router
from api.tag_routes import router as tag_router
from api.webhook_routes import router as webhook_router
from api.engine_admin_routes import router as engine_admin_router
from api.engine_control_routes import router as engine_control_router, host_router as engine_host_router
from api.routing_admin_routes import router as routing_admin_router
from api.projects_api import router as projects_router
from api.iam_routes import router as iam_router
from shared.error_catalog import render
from shared.i18n import LanguageMiddleware, language_headers, negotiate, use_lang
from api.openapi_docs import API_DESCRIPTION, API_VERSION, OPENAPI_TAGS

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# No provider token or JWT in any log line or traceback (spec 0003)
from shared.engines.redact import install_log_redaction  # noqa: E402
install_log_redaction()

settings = get_settings()

# Security schemes for Swagger UI
security_scheme_bearer = HTTPBearer()
security_scheme_apikey = APIKeyHeader(name="X-API-Key")

# Create FastAPI app
app = FastAPI(
    title="Ingestify API",
    description=API_DESCRIPTION,
    version=API_VERSION,
    openapi_tags=OPENAPI_TAGS,
    docs_url="/docs",
    redoc_url="/redoc",
    strict_content_type=False,  # keep accepting JSON bodies sent without a Content-Type (FastAPI 0.104 behaviour)
    swagger_ui_parameters={
        "persistAuthorization": True,  # Mantém token entre reloads
    }
)

# Add security schemes to OpenAPI
app.openapi_schema = None  # Force regeneration


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    from fastapi.openapi.utils import get_openapi
    import json

    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
        tags=app.openapi_tags,
    )

    # Replace default security scheme names with our custom names
    openapi_schema["components"]["securitySchemes"] = {
        "bearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "JWT de POST /auth/login (campo access_token). No Authorize, cole só o token, sem o prefixo Bearer. Obrigatório nas rotas x-access jwt/admin-session."
        },
        "apiKeyAuth": {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": "API key criada em POST /api-keys/, enviada no header X-API-Key. Não vale nas rotas que exigem sessão (x-access jwt/admin-session); com JWT junto, vale o JWT."
        }
    }

    # Replace security references in all paths
    for path in openapi_schema.get("paths", {}).values():
        for operation in path.values():
            if isinstance(operation, dict) and "security" in operation:
                new_security = []
                for security_req in operation["security"]:
                    # Replace HTTPBearer with bearerAuth
                    if "HTTPBearer" in security_req:
                        new_security.append({"bearerAuth": []})
                    # Replace APIKeyHeader with apiKeyAuth
                    elif "APIKeyHeader" in security_req:
                        new_security.append({"apiKeyAuth": []})
                    else:
                        new_security.append(security_req)
                operation["security"] = new_security

    from api.openapi_docs import annotate_openapi
    app.openapi_schema = annotate_openapi(openapi_schema, app.routes)
    return app.openapi_schema


app.openapi = custom_openapi

# Configure CORS
# Explicit allowlist: "*" combined with allow_credentials=True is rejected by
# browsers and would expose credentialed endpoints to any origin.
# The allowlist comes from CORS_ALLOWED_ORIGINS (comma-separated); its default
# covers local development only - production must set the real frontend origin.
cors_origins = settings.cors_origins
logger.info(f"CORS allowed origins: {cors_origins}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    # Methods actually exposed by the API (plus the CORS preflight verb).
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    # Headers the frontend / API clients actually send.
    allow_headers=["Authorization", "Content-Type", "Accept", "Accept-Language", "X-API-Key", "X-Source-Token",
                   "Idempotency-Key"],
)
# Outermost: sets the request language (Accept-Language) before anything raises.
app.add_middleware(LanguageMiddleware)


# Exception handlers
def validation_error_code(errors) -> str:
    """FILE_MISSING when the multipart `file` field never arrived (often a cut upload)."""
    for error in errors:
        if error.get("type") == "missing" and tuple(error.get("loc") or ()) == ("body", "file"):
            return "FILE_MISSING"
    return "VALIDATION_ERROR"


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """FastAPI's 422 (`detail` stays the list of errors) plus a top-level `code`."""
    errors = jsonable_encoder(exc.errors())
    return JSONResponse(status_code=422, content={"detail": errors, "code": validation_error_code(errors)})


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Global exception handler"""
    logger.error(f"Unhandled exception: {exc}", exc_info=True)

    # ServerErrorMiddleware runs outside LanguageMiddleware: negotiate again here.
    lang = negotiate(request.headers.get("accept-language") if request is not None else None)
    if settings.environment == "production":
        with use_lang(lang):
            message = render("INTERNAL_ERROR")
    else:
        message = str(exc)

    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": message,
            }
        },
        headers=language_headers(lang),
    )


def init_database_on_boot() -> None:
    """
    Schema guard, create_all and the spec 0004 boot steps (§ 4.3, step 5).

    The guard runs BEFORE init_db and OUTSIDE the try below on purpose: that
    try swallows every error unless ENVIRONMENT == "production", and production
    runs with ENVIRONMENT=development. A database that has `jobs` but not the
    0004 columns ends the process (SystemExit(1)) whatever ENVIRONMENT says.
    """
    from shared import database
    from shared.migration_0004 import boot_schema_guard, finish_boot_migration

    db_state = boot_schema_guard(database.engine)

    # Initialize MySQL database (create tables if they don't exist)
    try:
        logger.info("Initializing MySQL database...")
        database.init_db()
        logger.info("✓ MySQL database initialized successfully")
    except Exception as e:
        logger.error(f"✗ Failed to initialize MySQL database: {e}")
        if settings.environment == "production":
            raise  # Fail fast in production

    if db_state == "unreachable":
        return
    try:
        finish_boot_migration(database.engine, fresh=db_state == "empty")
    except Exception as e:
        logger.error(f"✗ Spec 0004 boot migration step failed: {e}", exc_info=True)
        if settings.environment == "production":
            raise


# Startup/Shutdown hooks, wired through `lifespan` at the end of this module
async def startup_event():
    """Initialize services on startup"""
    logger.info("Starting Ingestify API...")
    logger.info(f"Environment: {settings.environment}")
    logger.info(f"Redis host: {settings.redis_host}:{settings.redis_port}")
    logger.info(f"MySQL database: {settings.database_url.split('@')[-1] if '@' in settings.database_url else 'N/A'}")
    logger.info(f"Elasticsearch: {settings.elasticsearch_url}")
    logger.info(f"MinIO endpoint: {settings.minio_endpoint}")

    if settings.environment == "production":
        if settings.minio_secret_key == "minioadmin":
            logger.warning("SECURITY: MinIO is using the default credentials (minioadmin). Set MINIO_ROOT_PASSWORD.")
        if not settings.redis_password:
            logger.warning("SECURITY: Redis has no password. Set REDIS_PASSWORD (Redis must only be reachable internally).")

    # Spec 0019: say how the root user will be created (or why it cannot be yet)
    try:
        from shared.database import SessionLocal
        from shared.root import root_exists, root_pending, setup_token_required

        with SessionLocal() as db:
            if not root_exists(db) and not root_pending(db):
                logger.warning("SETUP: this installation has users but no root user; designate one with "
                               "scripts/make_admin.py --email <email> --root.")
            elif root_pending(db):
                if settings.environment.strip().lower() == "production" and not settings.root_setup_token.strip():
                    logger.warning("SETUP: no root user and no ROOT_SETUP_TOKEN: registration is closed until "
                                   "ROOT_SETUP_TOKEN is set.")
                elif setup_token_required():
                    logger.warning("SETUP: no root user yet: the first registration with ROOT_SETUP_TOKEN becomes root.")
                else:
                    logger.warning("SETUP: no root user yet: the first registered account becomes root.")
    except Exception as e:  # the database may be down; init_db reports that on its own
        logger.warning(f"SETUP: could not check for the root user: {e}")

    # Refuse to start with a missing or insecure JWT secret: anyone could forge tokens
    from shared.auth import validate_jwt_secret
    validate_jwt_secret(settings.jwt_secret_key)

    init_database_on_boot()

    # Spec 0020: default execution profiles once a root exists; never blocks the boot
    from shared.access.seed import seed_on_boot
    seed_on_boot()

    # Check Elasticsearch connection
    try:
        from shared.elasticsearch_client import get_es_client
        es_client = get_es_client()
        if es_client.health_check():
            logger.info("✓ Elasticsearch connection OK")
        else:
            logger.warning("✗ Elasticsearch not available (search features will be limited)")
    except Exception as e:
        logger.warning(f"✗ Elasticsearch connection failed: {e}")
        # Don't fail - ES is optional for core functionality

    # Check Redis connection
    try:
        from shared.redis_client import get_redis_client
        redis_client = get_redis_client()
        if redis_client.ping():
            logger.info("✓ Redis connection OK")
        else:
            logger.error("✗ Redis not available - API cannot function")
            if settings.environment == "production":
                raise RuntimeError("Redis connection required")
    except Exception as e:
        logger.error(f"✗ Redis connection failed: {e}")
        if settings.environment == "production":
            raise

    # Initialize MinIO and ensure buckets exist
    try:
        from shared.minio_client import get_minio_client
        logger.info("Initializing MinIO object storage...")
        minio_client = get_minio_client()

        # Test connection
        if minio_client.health_check():
            logger.info("✓ MinIO connection OK")
            logger.info(f"  - Credentials: {settings.minio_access_key} / {'*' * len(settings.minio_secret_key)}")
            logger.info(f"  - Buckets created: {settings.minio_bucket_uploads}, {settings.minio_bucket_pages}, {settings.minio_bucket_audio}, {settings.minio_bucket_results}")
        else:
            logger.warning("✗ MinIO not available (file storage will use filesystem fallback)")
    except Exception as e:
        logger.warning(f"✗ MinIO initialization failed: {e}")
        logger.warning("  Continuing with filesystem storage fallback")
        # Don't fail - MinIO is optional, we can use filesystem fallback

    # Watchdog for the dispatcher (spec 0003): with no route it only reads feature_routes
    if settings.engines_watchdog_enabled:
        import asyncio
        app.state.engines_watchdog = asyncio.create_task(_engines_watchdog())


async def _engines_watchdog():
    """Every 15 s: if a routed feature's dispatcher is down, place its local work from here"""
    import asyncio
    from starlette.concurrency import run_in_threadpool

    try:
        from workers.celery_app import celery_app
        from workers.engines.watchdog import INTERVAL_SECONDS, watchdog_round
    except ImportError as e:  # an API image older than its mounted code: rebuild it
        logger.warning(f"[ENGINES] Watchdog unavailable ({e}); routed work relies on worker-dispatch alone")
        return

    while True:
        await asyncio.sleep(INTERVAL_SECONDS)
        try:
            await run_in_threadpool(watchdog_round, celery=celery_app)
        except Exception as e:  # the API must never go down over its watchdog
            logger.warning(f"[ENGINES] Watchdog round failed: {e}")


async def shutdown_event():
    """Cleanup on shutdown"""
    logger.info("Shutting down Ingestify API...")
    task = getattr(app.state, "engines_watchdog", None)
    if task is not None:
        task.cancel()


# Include routers
app.include_router(auth_router, prefix="/auth", tags=["Authentication"])
app.include_router(apikey_router, prefix="/api-keys", tags=["API Keys"])
app.include_router(admin_router)  # Admin routes (already has /admin prefix)
app.include_router(admin_users_router)  # /admin/users, /admin/users/{user_id}
app.include_router(face_router)
app.include_router(datalake_router)
app.include_router(datalake_job_router)
app.include_router(image_router)  # Vision routes (already has /images prefix)
app.include_router(tag_router)  # GET /tags, PUT /jobs/{job_id}/tags
app.include_router(webhook_router)  # GET /webhooks/signing-secret
# Before engine_admin_router: /admin/engines/status must not match /admin/engines/{engine_id}
app.include_router(routing_admin_router)  # /admin/routing, /admin/engines/status (spec 0003)
app.include_router(engine_admin_router)  # /admin/engines, /admin/gpus (spec 0003)
from api import access_routes, transcribe_url_routes
app.include_router(access_routes.router)
app.include_router(transcribe_url_routes.router)  # POST /transcribe/url (spec 0029)
app.include_router(iam_router)  # /iam/*, /admin/iam/* (spec 0014 §4.9)
app.include_router(engine_control_router)
app.include_router(engine_host_router)
app.include_router(projects_router)  # GET /projects, /projects/resolve, /projects/{id}/folders/resolve
app.include_router(live_router)
app.include_router(router)


# Root endpoint
@app.get("/", summary="Identificação da API")
async def root():
    """Root endpoint"""
    return {
        "name": "Ingestify API",
        "version": app.version,
        "status": "running",
        "timestamp": datetime.utcnow().isoformat(),
        "docs": "/docs",
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "development",
    )


async def start_live_sweeper():
    if settings.live_transcription_enabled:
        import asyncio
        from api.live_routes import sweeper_loop
        app.state.live_sweeper = asyncio.create_task(sweeper_loop())


async def stop_live_sweeper():
    from contextlib import suppress
    import asyncio
    task = getattr(app.state, "live_sweeper", None)
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Startup in order (core services, then live sweeper); shutdown in reverse.

    A startup failure (e.g. an insecure JWT secret) propagates and aborts the boot;
    whatever already started is still shut down.
    """
    await startup_event()
    try:
        await start_live_sweeper()
        try:
            yield
        finally:
            await stop_live_sweeper()
    finally:
        await shutdown_event()


app.router.lifespan_context = lifespan
