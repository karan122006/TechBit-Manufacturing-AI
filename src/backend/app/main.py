"""Eunomic — FastAPI application entry point."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, dashboard, platform, documents, entities, exceptions, goods_receipts, integrations, matching, orgs, payments, purchase_orders, suppliers, uom, users
from app.config import check_production_settings, settings
from app.database import engine, init_db
from app.models.base import Base
from app.services.account_tokens import auth_rate_limiter

_problems = check_production_settings(settings)
if _problems:
    raise RuntimeError("Unsafe production settings: " + "; ".join(_problems))

# Bring the database schema up to date on startup
init_db()

app = FastAPI(
    title=settings.app_name,
    description="Manufacturing Finance Operations Platform — MVP Phase 2",
    version="2.0.0",
    debug=settings.app_debug,
)

# CORS middleware for frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def limit_request_size(request, call_next):
    """Refuse oversized bodies before they are read into memory (the web server has its own limit too)."""
    from fastapi.responses import JSONResponse

    length = request.headers.get("content-length")
    if length and length.isdigit():
        mb = 1024 * 1024
        limit = settings.max_upload_mb * mb * (20 if request.url.path.endswith("/batch-upload") else 1) + 2 * mb
        if int(length) > limit:
            return JSONResponse(status_code=413, content={"detail": f"File too large (limit {settings.max_upload_mb} MB per file)"})
    return await call_next(request)


@app.middleware("http")
async def throttle_auth_requests(request, call_next):
    """Cap unauthenticated auth calls per address, so one source can't spam sign-up, reset or sign-in."""
    from fastapi.responses import JSONResponse

    if request.url.path.startswith("/api/v1/auth/") and auth_rate_limiter.blocked(request):
        return JSONResponse(status_code=429, content={"detail": "Too many requests. Please wait a minute and try again."})
    return await call_next(request)


@app.middleware("http")
async def security_headers(request, call_next):
    """Standard hardening headers. The API serves data and file downloads, never embeddable HTML."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    if settings.is_production:
        response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    return response


# Include API routers
app.include_router(auth.router, prefix="/api/v1")
app.include_router(orgs.router, prefix="/api/v1")
app.include_router(users.router, prefix="/api/v1")
app.include_router(suppliers.router, prefix="/api/v1")
app.include_router(purchase_orders.router, prefix="/api/v1")
app.include_router(goods_receipts.router, prefix="/api/v1")
app.include_router(matching.router, prefix="/api/v1")
app.include_router(uom.router, prefix="/api/v1")
app.include_router(documents.router, prefix="/api/v1")
app.include_router(documents.invoice_router, prefix="/api/v1")
app.include_router(exceptions.router, prefix="/api/v1")
app.include_router(payments.router, prefix="/api/v1")
app.include_router(dashboard.router, prefix="/api/v1")
app.include_router(integrations.router, prefix="/api/v1")
app.include_router(integrations.deadlines_router, prefix="/api/v1")
app.include_router(integrations.admin_router, prefix="/api/v1")
app.include_router(entities.custom_fields_router, prefix="/api/v1")
app.include_router(entities.entities_router, prefix="/api/v1")
app.include_router(entities.invoice_entities_router, prefix="/api/v1")
app.include_router(platform.router, prefix="/api/v1")


@app.get("/")
def root():
    return {
        "app": settings.app_name,
        "version": "1.0.0",
        "status": "running",
        "phase": "1 — Foundation",
    }


@app.get("/health")
def health():
    return {"status": "healthy"}
