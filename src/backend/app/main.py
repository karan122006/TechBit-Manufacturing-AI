"""TechBit Manufacturing AI — FastAPI application entry point."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, dashboard, documents, entities, exceptions, goods_receipts, integrations, matching, orgs, payments, purchase_orders, suppliers, uom, users
from app.config import check_production_settings, settings
from app.database import engine, init_db
from app.models.base import Base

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
