"""Captura de produtos (WF-01), atualização de preços (WF-02) e importação manual.

Garantias:
- Deduplicação: produto global único por (marketplace, external_id); oferta única por
  (tenant, produto). Reexecutar uma captura atualiza, não duplica.
- Toda leitura de preço vira observação no histórico (exceto repetição idêntica em <10 min).
- Toda execução gera um ``sync_runs`` com contagens e erro classificado.
- Execuções agendadas usam trava por tenant no Redis: reprocessar é seguro.
- Falhas da integração atualizam o status da conta (ex.: credencial expirada).
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import redis
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import get_settings
from app.core.crypto import CryptoNotConfiguredError, DecryptionError
from app.core.ratelimit import get_redis
from app.db.session import TenantSession
from app.integrations.marketplaces import registry
from app.integrations.marketplaces.base import (
    IntegrationStatus,
    MarketplaceClient,
    MarketplaceError,
    NormalizedItem,
)
from app.integrations.marketplaces.mercadolivre import MercadoLivreTokens
from app.models import (
    DiscoverySearch,
    MarketplaceAccount,
    Offer,
    PriceObservation,
    Product,
    SyncRun,
)
from app.services import pricing

logger = logging.getLogger(__name__)

UNUSABLE = {IntegrationStatus.NOT_CONFIGURED, IntegrationStatus.PENDING_AUTHORIZATION}
MAX_SEARCHES_PER_TICK = 10
DUE_LOCK_SECONDS = 900


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class IngestResult:
    offer: Offer
    created: bool


# ---------------------------------------------------------------- ingestão


def _product_id(session: TenantSession, marketplace: str, external_id: str) -> uuid.UUID:
    session.execute(
        pg_insert(Product).values(id=uuid.uuid4(), marketplace=marketplace,
                                  external_id=external_id)
        .on_conflict_do_nothing(index_elements=["marketplace", "external_id"])
    )
    return session.scalars(
        select(Product.id).where(Product.marketplace == marketplace,
                                 Product.external_id == external_id)
    ).one()


def ingest(session: TenantSession, *, account: MarketplaceAccount | None, item: NormalizedItem,
           source: str, now: datetime | None = None, tenant_id: uuid.UUID | None = None,
           marketplace: str | None = None) -> IngestResult:
    """`account` None = produto lido da página (sem API): informe tenant_id e marketplace."""
    now = now or _now()
    tenant_id = account.tenant_id if account else tenant_id
    marketplace = account.marketplace if account else marketplace
    assert tenant_id is not None and marketplace is not None
    product_id = _product_id(session, marketplace, item.external_id)
    offer = session.scalar(
        select(Offer).where(Offer.tenant_id == tenant_id, Offer.product_id == product_id)
        .with_for_update()
    )
    created = offer is None
    if offer is None:
        offer = Offer(id=uuid.uuid4(), tenant_id=tenant_id, product_id=product_id,
                      marketplace=marketplace, external_id=item.external_id,
                      title=item.title)
        session.add(offer)
        previous: list[pricing.Observation] = []
    else:
        rows = session.execute(
            select(PriceObservation.price, PriceObservation.availability,
                   PriceObservation.observed_at)
            .where(PriceObservation.offer_id == offer.id,
                   PriceObservation.observed_at >= now - pricing.WINDOW)
            .order_by(PriceObservation.observed_at.desc())
            .limit(500)
        ).all()
        previous = [pricing.Observation(r.price, r.availability, r.observed_at) for r in rows]

    last = previous[0] if previous else None
    if not pricing.is_duplicate_reading(last, item.price, item.availability, now):
        session.add(PriceObservation(
            id=uuid.uuid4(), tenant_id=tenant_id, offer_id=offer.id, price=item.price,
            list_price=item.list_price, currency=item.currency, availability=item.availability,
            source=source, observed_at=now,
        ))
        history = previous
    else:
        history = previous[1:]  # a leitura repetida não conta como "anterior" de si mesma

    a = pricing.assess(price=item.price, list_price=item.list_price,
                       availability=item.availability, now=now, previous=history,
                       review_pct=get_settings().price_change_review_pct)
    if account is not None:
        offer.marketplace_account_id = account.id
    offer.title = item.title
    offer.product_url = item.product_url
    offer.image_url = item.image_url
    offer.category_id = item.category_id or offer.category_id
    offer.currency = item.currency
    offer.current_price = item.price
    offer.list_price = item.list_price
    offer.availability = item.availability
    offer.rating = item.rating
    offer.rating_count = item.rating_count
    offer.price_checked_at = now
    offer.price_status = a.price_status
    offer.reference_price = a.reference_price
    offer.reference_price_source = a.reference_source
    offer.discount_pct = a.discount_pct
    offer.lowest_price_30d = a.lowest_price_30d
    session.flush()
    return IngestResult(offer, created)


# ---------------------------------------------------------------- execução genérica


def _client(session: TenantSession, account: MarketplaceAccount) -> MarketplaceClient:
    def persist(tokens: MercadoLivreTokens) -> None:
        # Refresh token do ML é de uso único: commit imediato para não perdê-lo num rollback.
        registry.store_credentials(account, tokens)
        account.token_expires_at = tokens.expires_at
        session.commit()

    return registry.build_client(account, on_tokens_refreshed=persist)


def _start_run(session: TenantSession, *, tenant_id: uuid.UUID, kind: str, trigger: str,
               account: MarketplaceAccount | None, search: DiscoverySearch | None) -> SyncRun:
    run = SyncRun(id=uuid.uuid4(), tenant_id=tenant_id, kind=kind, trigger=trigger,
                  status="running", marketplace_account_id=account.id if account else None,
                  search_id=search.id if search else None, started_at=_now())
    session.add(run)
    session.commit()
    return run


def _finish(run: SyncRun, status: str, *, code: str | None = None,
            detail: str | None = None) -> None:
    run.status, run.error_code, run.error_detail, run.finished_at = status, code, detail, _now()


def _fail(session: TenantSession, run: SyncRun, account: MarketplaceAccount | None,
          exc: Exception) -> None:
    session.rollback()
    session.add(run)
    if isinstance(exc, MarketplaceError):
        _finish(run, "failed", code=exc.code, detail=exc.detail or str(exc))
        if account is not None and exc.account_status is not None:
            account.status = exc.account_status.value
            account.status_detail = str(exc)
            account.last_checked_at = _now()
    elif isinstance(exc, CryptoNotConfiguredError):
        _finish(run, "failed", code="crypto_not_configured",
                detail="CREDENTIALS_ENCRYPTION_KEYS não configurado")
    elif isinstance(exc, DecryptionError):
        _finish(run, "failed", code="credentials_unreadable",
                detail="Credenciais não puderam ser decifradas (chave ausente ou trocada)")
        if account is not None:
            account.status = IntegrationStatus.ERROR.value
            account.status_detail = "Credenciais ilegíveis: reconfigure a conta"
    else:
        logger.exception("falha inesperada em sincronização", extra={"run_id": str(run.id)})
        _finish(run, "failed", code="internal_error", detail=type(exc).__name__)
    session.commit()


def _mark_account_ok(account: MarketplaceAccount) -> None:
    if account.status != IntegrationStatus.ACTIVE.value:
        account.status = IntegrationStatus.ACTIVE.value
        account.status_detail = None
    account.last_checked_at = _now()


def _usable(account: MarketplaceAccount) -> bool:
    return account.status not in {s.value for s in UNUSABLE}


# ---------------------------------------------------------------- captura (WF-01)


def run_discovery(session: TenantSession, search: DiscoverySearch, *, trigger: str) -> SyncRun:
    account = session.get(MarketplaceAccount, search.marketplace_account_id)
    assert account is not None
    run = _start_run(session, tenant_id=search.tenant_id, kind="discovery", trigger=trigger,
                     account=account, search=search)
    now = _now()
    search.last_run_at = now
    search.next_run_at = now + timedelta(minutes=search.interval_minutes)
    if not _usable(account):
        _finish(run, "skipped", code=account.status,
                detail="Conta de marketplace não configurada ou não autorizada")
        session.commit()
        return run
    try:
        items = _client(session, account).search(
            keywords=search.keywords, category_id=search.category_id, limit=search.max_results)
        run.items_found = len(items)
        for item in items:
            result = ingest(session, account=account, item=item, source="discovery", now=now)
            if result.created:
                run.items_new += 1
            else:
                run.items_updated += 1
        _mark_account_ok(account)
        _finish(run, "succeeded")
        session.commit()
    except Exception as exc:  # noqa: BLE001 — classificado em _fail; nada é engolido
        _fail(session, run, account, exc)
        session.add(search)
        search.last_run_at = now
        search.next_run_at = now + timedelta(minutes=search.interval_minutes)
        session.commit()
    return run


def _acquire(key: str) -> bool:
    try:
        return bool(get_redis().set(key, b"1", nx=True, ex=DUE_LOCK_SECONDS))
    except redis.RedisError:
        # Sem Redis não há como garantir exclusão mútua: não executa (fail-closed).
        logger.error("trava indisponível; execução agendada adiada", extra={"lock": key})
        return False


def _release(key: str) -> None:
    try:
        get_redis().delete(key)
    except redis.RedisError:
        pass


def run_due_discovery(session: TenantSession, tenant_id: uuid.UUID) -> dict:
    key = f"lock:discovery:{tenant_id}"
    if not _acquire(key):
        return {"status": "skipped", "reason": "already_running_or_lock_unavailable", "runs": []}
    try:
        now = _now()
        due = session.scalars(
            select(DiscoverySearch)
            .where(DiscoverySearch.active.is_(True),
                   or_(DiscoverySearch.next_run_at.is_(None), DiscoverySearch.next_run_at <= now))
            .order_by(DiscoverySearch.next_run_at.asc().nulls_first())
            .limit(MAX_SEARCHES_PER_TICK)
        ).all()
        runs = [run_discovery(session, s, trigger="schedule") for s in due]
        return {"status": "ok", "runs": [_summary(r) for r in runs]}
    finally:
        _release(key)


# ---------------------------------------------------------------- preços (WF-02)


def refresh_prices(session: TenantSession, tenant_id: uuid.UUID, *, trigger: str,
                   limit: int = 100, account_id: uuid.UUID | None = None) -> dict:
    key = f"lock:prices:{tenant_id}"
    if not _acquire(key):
        return {"status": "skipped", "reason": "already_running_or_lock_unavailable", "runs": []}
    try:
        stale_before = _now() - timedelta(minutes=get_settings().price_max_age_minutes // 2)
        q = (select(Offer.marketplace_account_id, Offer.external_id)
             .where(Offer.marketplace_account_id.is_not(None),
                    or_(Offer.price_checked_at.is_(None), Offer.price_checked_at < stale_before))
             .order_by(Offer.price_checked_at.asc().nulls_first())
             .limit(limit))
        if account_id:
            q = q.where(Offer.marketplace_account_id == account_id)
        by_account: dict[uuid.UUID, list[str]] = {}
        for acc_id, ext in session.execute(q).all():
            by_account.setdefault(acc_id, []).append(ext)
        runs = []
        for acc_id, ids in by_account.items():
            account = session.get(MarketplaceAccount, acc_id)
            if account is not None:
                runs.append(_refresh_account(session, account, ids, trigger))
        return {"status": "ok", "runs": [_summary(r) for r in runs]}
    finally:
        _release(key)


def _refresh_account(session: TenantSession, account: MarketplaceAccount, ids: list[str],
                     trigger: str) -> SyncRun:
    run = _start_run(session, tenant_id=account.tenant_id, kind="price_refresh",
                     trigger=trigger, account=account, search=None)
    if not _usable(account):
        _finish(run, "skipped", code=account.status,
                detail="Conta de marketplace não configurada ou não autorizada")
        session.commit()
        return run
    try:
        now = _now()
        items = _client(session, account).get_items(ids)
        returned = {i.external_id for i in items}
        for item in items:
            ingest(session, account=account, item=item, source="refresh", now=now)
        # Itens que a API não devolveu: disponibilidade desconhecida, sem preço divulgável.
        for ext in set(ids) - returned:
            ingest(session, account=account, now=now, source="refresh", item=NormalizedItem(
                external_id=ext, title=_title(session, account, ext), product_url=None,
                image_url=None, price=None, currency="BRL", list_price=None,
                availability="unknown"))
        run.items_found = len(items)
        run.items_updated = len(ids)
        _mark_account_ok(account)
        _finish(run, "succeeded" if len(returned) == len(set(ids)) else "partial",
                detail=None if len(returned) == len(set(ids))
                else f"{len(set(ids) - returned)} item(ns) não retornado(s) pela API")
        session.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(session, run, account, exc)
    return run


def _title(session: TenantSession, account: MarketplaceAccount, external_id: str) -> str:
    return session.scalar(
        select(Offer.title).where(Offer.marketplace == account.marketplace,
                                  Offer.external_id == external_id)
    ) or external_id


# ---------------------------------------------------------------- importação manual


def import_items(session: TenantSession, account: MarketplaceAccount,
                 external_ids: list[str]) -> tuple[SyncRun, list[Offer]]:
    run = _start_run(session, tenant_id=account.tenant_id, kind="manual_import",
                     trigger="manual", account=account, search=None)
    offers: list[Offer] = []
    if not _usable(account):
        _finish(run, "skipped", code=account.status,
                detail="Conta de marketplace não configurada ou não autorizada")
        session.commit()
        return run, offers
    try:
        now = _now()
        items = _client(session, account).get_items(external_ids)
        for item in items:
            r = ingest(session, account=account, item=item, source="manual", now=now)
            offers.append(r.offer)
            run.items_new += int(r.created)
            run.items_updated += int(not r.created)
        run.items_found = len(items)
        _mark_account_ok(account)
        _finish(run, "succeeded" if items else "partial",
                detail=None if items else "O marketplace não retornou o produto informado")
        session.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(session, run, account, exc)
    return run, offers


def _summary(run: SyncRun) -> dict:
    return {"id": str(run.id), "kind": run.kind, "status": run.status,
            "items_found": run.items_found, "items_new": run.items_new,
            "items_updated": run.items_updated, "error_code": run.error_code}


# ---------------------------------------------------------------- leitura de página (sem API)


def import_from_page(session: TenantSession, tenant_id: uuid.UUID, url: str) -> tuple[SyncRun, Offer | None]:
    """Importa/atualiza um produto lendo a página pública da loja (origem "page")."""
    from app.integrations import page_reader

    run = _start_run(session, tenant_id=tenant_id, kind="manual_import", trigger="manual",
                     account=None, search=None)
    try:
        marketplace, item = page_reader.read_product_page(url)
        # Vincula à conta do marketplace (se houver) só para usar a tag de afiliado dela.
        account = session.scalar(select(MarketplaceAccount)
                                 .where(MarketplaceAccount.marketplace == marketplace)
                                 .order_by(MarketplaceAccount.created_at).limit(1))
        result = ingest(session, account=None, tenant_id=tenant_id, marketplace=marketplace,
                        item=item, source="page")
        if account is not None and result.offer.marketplace_account_id is None:
            result.offer.marketplace_account_id = account.id
        run.marketplace_account_id = account.id if account else None
        run.items_found = 1
        run.items_new, run.items_updated = int(result.created), int(not result.created)
        _finish(run, "succeeded")
        session.commit()
        return run, result.offer
    except Exception as exc:  # noqa: BLE001
        _fail(session, run, None, exc)
        return run, None
