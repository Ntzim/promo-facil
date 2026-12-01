"""Marketplaces suportados, contas do tenant e callback OAuth do Mercado Livre."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.deps import DbSession, RequestContext, request_meta, require_permission, require_user
from app.core.config import get_settings
from app.integrations.marketplaces.amazon import AmazonCredentials
from app.integrations.marketplaces.registry import MARKETPLACES
from app.services import marketplaces as svc

router = APIRouter(tags=["marketplaces"])


def perm(*codes: str):
    return Annotated[RequestContext, Depends(require_permission(*codes))]


class MarketplaceOut(BaseModel):
    code: str
    name: str
    auth: str
    verified_live: bool
    platform_configured: bool
    capabilities: dict[str, Any]
    notes: list[str]


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    marketplace: str
    label: str
    affiliate_tag: str | None
    external_account_id: str | None
    status: str
    status_detail: str | None
    has_credentials: bool
    token_expires_at: datetime | None
    last_checked_at: datetime | None
    created_at: datetime


def _out(acc) -> AccountOut:
    return AccountOut(
        id=acc.id, marketplace=acc.marketplace, label=acc.label,
        affiliate_tag=acc.affiliate_tag, external_account_id=acc.external_account_id,
        status=acc.status, status_detail=acc.status_detail,
        has_credentials=svc.has_credentials(acc), token_expires_at=acc.token_expires_at,
        last_checked_at=acc.last_checked_at, created_at=acc.created_at,
    )


Label = Annotated[str, Field(min_length=2, max_length=60)]
PartnerTag = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{3,64}$")]


class AmazonIn(BaseModel):
    label: Label
    partner_tag: PartnerTag
    credential_id: str = Field(min_length=4, max_length=200)
    credential_secret: SecretStr = Field(min_length=4, max_length=500)
    version: Literal["3.1", "3.2", "3.3"] = "3.1"
    marketplace: str = Field(default="www.amazon.com.br", pattern=r"^www\.amazon\.[a-z.]+$")


class AmazonPatch(BaseModel):
    label: Label | None = None
    partner_tag: PartnerTag | None = None
    # Credenciais só são trocadas se id E secret vierem juntos.
    credential_id: str | None = Field(default=None, min_length=4, max_length=200)
    credential_secret: SecretStr | None = Field(default=None, min_length=4, max_length=500)
    version: Literal["3.1", "3.2", "3.3"] = "3.1"
    marketplace: str = Field(default="www.amazon.com.br", pattern=r"^www\.amazon\.[a-z.]+$")


class MercadoLivreIn(BaseModel):
    label: Label


@router.get("/marketplaces", response_model=list[MarketplaceOut])
def list_marketplaces(ctx: perm("products:read")):
    s = get_settings()
    return [
        MarketplaceOut(
            code=m.code, name=m.name, auth=m.auth, verified_live=m.verified_live,
            platform_configured=(s.mercadolivre_configured if m.code == "mercadolivre" else True),
            capabilities=m.capabilities.__dict__, notes=m.notes,
        )
        for m in MARKETPLACES.values()
    ]


@router.get("/marketplace-accounts", response_model=list[AccountOut])
def list_accounts(ctx: perm("products:read")):
    return [_out(a) for a in svc.list_accounts(ctx)]


@router.post("/marketplace-accounts/amazon", response_model=AccountOut,
             status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_user)])
def create_amazon(body: AmazonIn, ctx: perm("marketplaces:manage")):
    creds = AmazonCredentials(credential_id=body.credential_id,
                              credential_secret=body.credential_secret, version=body.version,
                              marketplace=body.marketplace)
    return _out(svc.create_amazon(ctx, label=body.label, partner_tag=body.partner_tag,
                                  credentials=creds))


@router.patch("/marketplace-accounts/{account_id}/amazon", response_model=AccountOut,
              dependencies=[Depends(require_user)])
def update_amazon(account_id: uuid.UUID, body: AmazonPatch, ctx: perm("marketplaces:manage")):
    creds = None
    if body.credential_id and body.credential_secret:
        creds = AmazonCredentials(credential_id=body.credential_id,
                                  credential_secret=body.credential_secret,
                                  version=body.version, marketplace=body.marketplace)
    return _out(svc.update_amazon(ctx, account_id, label=body.label,
                                  partner_tag=body.partner_tag, credentials=creds))


@router.post("/marketplace-accounts/mercadolivre", response_model=AccountOut,
             status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_user)])
def create_mercadolivre(body: MercadoLivreIn, ctx: perm("marketplaces:manage")):
    return _out(svc.create_mercadolivre(ctx, label=body.label))


@router.post("/marketplace-accounts/{account_id}/oauth/start",
             dependencies=[Depends(require_user)])
def start_oauth(account_id: uuid.UUID, ctx: perm("marketplaces:manage")):
    return {"authorization_url": svc.start_mercadolivre_oauth(ctx, account_id)}


class TagIn(BaseModel):
    affiliate_tag: str = Field(min_length=3, max_length=2000)


@router.put("/marketplace-accounts/{account_id}/affiliate-tag", response_model=AccountOut,
            dependencies=[Depends(require_user)])
def set_affiliate_tag(account_id: uuid.UUID, body: TagIn, ctx: perm("marketplaces:manage")):
    """Amazon: partner tag. Mercado Livre: usuario:ID ou a URL longa do Gerador de Links."""
    return _out(svc.set_affiliate_tag(ctx, account_id, body.affiliate_tag))


@router.post("/marketplace-accounts/{account_id}/check", response_model=AccountOut)
def check_account(account_id: uuid.UUID, ctx: perm("marketplaces:manage")):
    return _out(svc.check_account(ctx, account_id))


@router.delete("/marketplace-accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(require_user)])
def delete_account(account_id: uuid.UUID, ctx: perm("marketplaces:manage")):
    svc.delete_account(ctx, account_id)


@router.get("/integrations/mercadolivre/callback", include_in_schema=False)
def mercadolivre_callback(
    request: Request,
    db: DbSession,
    code: Annotated[str | None, Query(max_length=512)] = None,
    state: Annotated[str | None, Query(max_length=128)] = None,
    error: Annotated[str | None, Query(max_length=128)] = None,
):
    # Público por natureza (redirecionamento do Mercado Livre). A ligação com o tenant e o
    # usuário vem do `state` de uso único guardado no Redis no início do fluxo.
    target = svc.finish_mercadolivre_oauth(db, state=state, code=code, error=error,
                                           meta=request_meta(request))
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)
