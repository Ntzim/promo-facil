from fastapi import APIRouter

from app.api.v1 import auth, catalog, distribution, health, marketplaces, tenant

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(tenant.router)
api_router.include_router(marketplaces.router)
api_router.include_router(catalog.router)
api_router.include_router(distribution.router)
