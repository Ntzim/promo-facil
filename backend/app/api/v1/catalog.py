"""Produtos (ofertas do tenant), histórico de preços, buscas de captura e execuções."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select

from app.api.deps import RequestContext, require_permission
from app.api.errors import ApiError, not_found
from app.core.config import get_settings
from app.integrations.marketplaces.registry import ProductRefError, parse_product_ref
from app.models import DiscoverySearch, MarketplaceAccount, Offer, PriceObservation, SyncRun
from app.services import audit, catalog, pricing

router = APIRouter(tags=["catálogo"])


def perm(*codes: str):
    return Annotated[RequestContext, Depends(require_permission(*codes))]


# ---------------------------------------------------------------- schemas


class OfferOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    product_id: uuid.UUID
    marketplace_account_id: uuid.UUID | None
    marketplace: str
    external_id: str
    title: str
    product_url: str | None
    image_url: str | None
    category_id: str | None
    currency: str
    current_price: Decimal | None
    list_price: Decimal | None
    availability: str
    rating: Decimal | None
    rating_count: int | None
    price_checked_at: datetime | None
    price_fresh: bool = False
    price_status: str
    reference_price: Decimal | None
    reference_price_source: str | None
    discount_pct: Decimal | None
    lowest_price_30d: Decimal | None
    status: str
    created_at: datetime


class OfferPage(BaseModel):
    items: list[OfferOut]
    total: int


class ObservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    price: Decimal | None
    list_price: Decimal | None
    currency: str
    availability: str
    source: str
    observed_at: datetime


class OfferDetail(OfferOut):
    history: list[ObservationOut]


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    trigger: str
    status: str
    search_id: uuid.UUID | None
    marketplace_account_id: uuid.UUID | None
    items_found: int
    items_new: int
    items_updated: int
    error_code: str | None
    error_detail: str | None
    started_at: datetime
    finished_at: datetime | None


class ImportIn(BaseModel):
    marketplace_account_id: uuid.UUID
    ref: str = Field(min_length=6, max_length=2000, description="Link oficial ou ID (ASIN/MLB)")


class ImportOut(BaseModel):
    run: RunOut
    offer: OfferOut | None


def _offer_out(o: Offer) -> OfferOut:
    out = OfferOut.model_validate(o)
    out.price_fresh = pricing.is_fresh(o.price_checked_at, datetime.now(UTC),
                                       get_settings().price_max_age_minutes)
    return out


# ---------------------------------------------------------------- produtos


@router.get("/products", response_model=OfferPage)
def list_products(
    ctx: perm("products:read"),
    q: Annotated[str | None, Query(max_length=100)] = None,
    marketplace: Literal["amazon", "mercadolivre"] | None = None,
    availability: Literal["in_stock", "out_of_stock", "unknown"] | None = None,
    with_discount: bool = False,
    sort: Literal["recent", "discount", "price_asc", "price_desc"] = "recent",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
):
    stmt = select(Offer)
    if q:
        like = f"%{q.replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(or_(Offer.title.ilike(like, escape="\\"), Offer.external_id == q))
    if marketplace:
        stmt = stmt.where(Offer.marketplace == marketplace)
    if availability:
        stmt = stmt.where(Offer.availability == availability)
    if with_discount:
        stmt = stmt.where(Offer.discount_pct.is_not(None))
    total = ctx.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    order = {
        "recent": Offer.updated_at.desc(),
        "discount": Offer.discount_pct.desc().nulls_last(),
        "price_asc": Offer.current_price.asc().nulls_last(),
        "price_desc": Offer.current_price.desc().nulls_last(),
    }[sort]
    rows = ctx.session.scalars(stmt.order_by(order, Offer.id).limit(limit).offset(offset)).all()
    return OfferPage(items=[_offer_out(o) for o in rows], total=total)


@router.get("/products/{offer_id}", response_model=OfferDetail)
def get_product(offer_id: uuid.UUID, ctx: perm("products:read")):
    o = ctx.session.get(Offer, offer_id)
    if o is None:
        raise not_found("Produto não encontrado")
    history = ctx.session.scalars(
        select(PriceObservation).where(PriceObservation.offer_id == o.id)
        .order_by(PriceObservation.observed_at.desc()).limit(200)
    ).all()
    base = _offer_out(o).model_dump()
    return OfferDetail(**base, history=[ObservationOut.model_validate(h) for h in history])


def _run_error(run: SyncRun) -> ApiError:
    if run.status == "skipped":
        return ApiError(409, "integration_not_ready",
                        "A conta de marketplace ainda não está configurada/autorizada.")
    return ApiError(502, run.error_code or "integration_error",
                    run.error_detail or "Falha na integração com o marketplace.")


@router.post("/products", response_model=ImportOut, status_code=status.HTTP_201_CREATED)
def import_product(body: ImportIn, ctx: perm("products:write")):
    account = ctx.session.get(MarketplaceAccount, body.marketplace_account_id)
    if account is None:
        raise not_found("Conta de marketplace não encontrada")
    try:
        external_id = parse_product_ref(account.marketplace, body.ref)
    except ProductRefError as exc:
        raise ApiError(422, "invalid_product_ref", str(exc)) from exc
    run, offers = catalog.import_items(ctx.session, account, [external_id])
    if run.status not in ("succeeded", "partial"):
        raise _run_error(run)
    if offers:
        audit.record(ctx.session, action="product.imported", actor_type=ctx.principal.kind,
                     actor_id=ctx.principal.actor_id, tenant_id=ctx.principal.tenant_id,
                     entity_type="offer", entity_id=offers[0].id,
                     details={"external_id": external_id}, ip_hash=ctx.meta.ip_hash,
                     request_id=ctx.meta.request_id)
        ctx.session.commit()
    return ImportOut(run=RunOut.model_validate(run),
                     offer=_offer_out(offers[0]) if offers else None)


class PageImportIn(BaseModel):
    url: str = Field(min_length=12, max_length=2000)


@router.post("/products/from-page", response_model=ImportOut, status_code=status.HTTP_201_CREATED)
def import_from_page(body: PageImportIn, ctx: perm("products:write")):
    """Lê a página pública do produto (sem API). Ver aviso em app/integrations/page_reader.py."""
    from app.integrations.page_reader import detect_marketplace

    try:
        parse_product_ref(detect_marketplace(body.url), body.url)
    except ProductRefError as exc:
        raise ApiError(422, "invalid_product_ref", str(exc)) from exc
    run, offer = catalog.import_from_page(ctx.session, ctx.principal.tenant_id, body.url)
    if run.status != "succeeded" or offer is None:
        raise _run_error(run)
    audit.record(ctx.session, action="product.imported_from_page", actor_type=ctx.principal.kind,
                 actor_id=ctx.principal.actor_id, tenant_id=ctx.principal.tenant_id,
                 entity_type="offer", entity_id=offer.id, details={"external_id": offer.external_id},
                 ip_hash=ctx.meta.ip_hash, request_id=ctx.meta.request_id)
    ctx.session.commit()
    return ImportOut(run=RunOut.model_validate(run), offer=_offer_out(offer))


class SyncIn(BaseModel):
    search_id: uuid.UUID


@router.post("/products/sync", response_model=RunOut)
def sync_products(body: SyncIn, ctx: perm("discovery:run")):
    search = ctx.session.get(DiscoverySearch, body.search_id)
    if search is None:
        raise not_found("Busca não encontrada")
    return RunOut.model_validate(catalog.run_discovery(ctx.session, search, trigger="manual"))


# ---------------------------------------------------------------- buscas de captura


class SearchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    marketplace_account_id: uuid.UUID
    name: str
    keywords: str | None
    category_id: str | None
    max_results: int
    interval_minutes: int
    active: bool
    last_run_at: datetime | None
    next_run_at: datetime | None
    created_at: datetime


class SearchIn(BaseModel):
    marketplace_account_id: uuid.UUID
    name: str = Field(min_length=2, max_length=80)
    keywords: str | None = Field(default=None, min_length=2, max_length=200)
    category_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,40}$")
    max_results: int = Field(default=20, ge=1, le=50)
    interval_minutes: int = Field(default=360, ge=15, le=10080)
    active: bool = True

    @model_validator(mode="after")
    def _criteria(self):
        if not self.keywords and not self.category_id:
            raise ValueError("Informe palavras-chave ou categoria")
        return self


class SearchPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    keywords: str | None = Field(default=None, min_length=2, max_length=200)
    category_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,40}$")
    max_results: int | None = Field(default=None, ge=1, le=50)
    interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    active: bool | None = None


def _validate_for_account(account: MarketplaceAccount, keywords: str | None) -> None:
    if account.marketplace == "amazon" and not keywords:
        raise ApiError(422, "keywords_required", "Buscas na Amazon exigem palavras-chave")


@router.get("/discovery/searches", response_model=list[SearchOut])
def list_searches(ctx: perm("products:read")):
    return ctx.session.scalars(select(DiscoverySearch).order_by(DiscoverySearch.created_at)).all()


@router.post("/discovery/searches", response_model=SearchOut, status_code=status.HTTP_201_CREATED)
def create_search(body: SearchIn, ctx: perm("products:write")):
    account = ctx.session.get(MarketplaceAccount, body.marketplace_account_id)
    if account is None:
        raise not_found("Conta de marketplace não encontrada")
    _validate_for_account(account, body.keywords)
    s = DiscoverySearch(id=uuid.uuid4(), tenant_id=ctx.principal.tenant_id,
                        **body.model_dump(), next_run_at=datetime.now(UTC))
    ctx.session.add(s)
    ctx.session.commit()
    return s


@router.patch("/discovery/searches/{search_id}", response_model=SearchOut)
def update_search(search_id: uuid.UUID, body: SearchPatch, ctx: perm("products:write")):
    s = ctx.session.get(DiscoverySearch, search_id, with_for_update=True)
    if s is None:
        raise not_found("Busca não encontrada")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(s, k, v)
    if not s.keywords and not s.category_id:
        raise ApiError(422, "criteria_required", "Informe palavras-chave ou categoria")
    account = ctx.session.get(MarketplaceAccount, s.marketplace_account_id)
    if account is not None:
        _validate_for_account(account, s.keywords)
    if body.interval_minutes is not None and s.last_run_at:
        s.next_run_at = s.last_run_at + timedelta(minutes=s.interval_minutes)
    ctx.session.commit()
    return s


@router.delete("/discovery/searches/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_search(search_id: uuid.UUID, ctx: perm("products:write")):
    s = ctx.session.get(DiscoverySearch, search_id)
    if s is None:
        raise not_found("Busca não encontrada")
    ctx.session.delete(s)
    ctx.session.commit()


@router.get("/sync-runs", response_model=list[RunOut])
def list_runs(
    ctx: perm("products:read"),
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    kind: Literal["discovery", "price_refresh", "manual_import"] | None = None,
):
    q = select(SyncRun).order_by(SyncRun.started_at.desc()).limit(limit)
    if kind:
        q = q.where(SyncRun.kind == kind)
    return ctx.session.scalars(q).all()


# ---------------------------------------------------------------- automação (n8n)


class RefreshIn(BaseModel):
    limit: int = Field(default=100, ge=1, le=500)
    marketplace_account_id: uuid.UUID | None = None


@router.post("/automation/discovery/run-due", tags=["automação"])
def automation_run_due(ctx: perm("discovery:run")):
    """WF-01: executa as buscas vencidas do tenant. Idempotente sob concorrência (trava)."""
    return catalog.run_due_discovery(ctx.session, ctx.principal.tenant_id)


@router.post("/automation/prices/refresh", tags=["automação"])
def automation_refresh_prices(ctx: perm("discovery:run"), body: RefreshIn | None = None):
    """WF-02: atualiza os preços mais antigos. Idempotente sob concorrência (trava)."""
    body = body or RefreshIn()
    return catalog.refresh_prices(ctx.session, ctx.principal.tenant_id, trigger="schedule",
                                  limit=body.limit, account_id=body.marketplace_account_id)
