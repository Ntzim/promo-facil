"""Models SQLAlchemy. Importe aqui cada model novo para o Alembic enxergá-lo."""

from app.models.billing import Subscription, SubscriptionPlan
from app.models.catalog import (
    DiscoverySearch,
    MarketplaceAccount,
    Offer,
    PriceObservation,
    Product,
    SyncRun,
)
from app.models.distribution import (
    Channel,
    ChannelDestination,
    DispatchSettings,
    Publication,
)
from app.models.identity import (
    AuditLog,
    Invitation,
    Permission,
    RefreshToken,
    Role,
    ServiceToken,
    Tenant,
    TenantMembership,
    User,
    role_permissions,
)

__all__ = [
    "Channel",
    "ChannelDestination",
    "DispatchSettings",
    "Publication",
    "DiscoverySearch",
    "MarketplaceAccount",
    "Offer",
    "PriceObservation",
    "Product",
    "SyncRun",
    "AuditLog",
    "Invitation",
    "Permission",
    "RefreshToken",
    "Role",
    "ServiceToken",
    "Subscription",
    "SubscriptionPlan",
    "Tenant",
    "TenantMembership",
    "User",
    "role_permissions",
]
