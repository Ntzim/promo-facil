// Espelha os schemas da API (backend/app/api/v1). Manter em sincronia.

export type RoleCode = "owner" | "admin" | "operator" | "viewer";

export type TenantRef = { id: string; name: string; slug: string };

export type Me = {
  user_id: string;
  email: string;
  full_name: string;
  tenant: TenantRef;
  role: RoleCode;
  permissions: string[];
  memberships: TenantRef[];
};

export type TokenResponse = {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  tenant_id: string;
};

export type Plan = {
  code: string;
  name: string;
  price_brl: string;
  limits: Record<string, number | null>;
  status: string;
};

export type Tenant = {
  id: string;
  name: string;
  slug: string;
  status: string;
  created_at: string;
  plan: Plan | null;
};

export type Member = {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: RoleCode;
  status: "active" | "disabled";
  created_at: string;
  last_login_at: string | null;
};

export type Invitation = {
  id: string;
  email: string;
  role: RoleCode;
  expires_at: string;
  created_at: string;
};

export type InvitationCreated = Invitation & { token: string };

export type ServiceToken = {
  id: string;
  name: string;
  role: RoleCode;
  token_prefix: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
};

export type ServiceTokenCreated = ServiceToken & { token: string };

export type AuditEntry = {
  id: string;
  created_at: string;
  actor_type: string;
  actor_id: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, unknown>;
};

export type HealthComponent = { status: "ok" | "error"; latency_ms: number; detail: string | null };
export type Health = { status: "ok" | "degraded"; components: Record<string, HealthComponent> };

// ---------------------------------------------------------------- Sprint 2: catálogo

export type MarketplaceCode = "amazon" | "mercadolivre";

export type IntegrationStatus =
  | "not_configured"
  | "pending_authorization"
  | "unverified"
  | "active"
  | "degraded"
  | "credentials_expired"
  | "error";

export type MarketplaceInfo = {
  code: MarketplaceCode;
  name: string;
  auth: "client_credentials" | "oauth_authorization_code";
  verified_live: boolean;
  platform_configured: boolean;
  capabilities: Record<string, boolean | number | string>;
  notes: string[];
};

export type MarketplaceAccount = {
  id: string;
  marketplace: MarketplaceCode;
  label: string;
  affiliate_tag: string | null;
  external_account_id: string | null;
  status: IntegrationStatus;
  status_detail: string | null;
  has_credentials: boolean;
  token_expires_at: string | null;
  last_checked_at: string | null;
  created_at: string;
};

export type Availability = "in_stock" | "out_of_stock" | "unknown";

export type Offer = {
  id: string;
  product_id: string;
  marketplace_account_id: string | null;
  marketplace: MarketplaceCode;
  external_id: string;
  title: string;
  product_url: string | null;
  image_url: string | null;
  category_id: string | null;
  currency: string;
  current_price: string | null;
  list_price: string | null;
  availability: Availability;
  rating: string | null;
  rating_count: number | null;
  price_checked_at: string | null;
  price_fresh: boolean;
  price_status: "unverified" | "confirmed" | "needs_review";
  reference_price: string | null;
  reference_price_source: "observed_median_30d" | "api_list_price" | null;
  discount_pct: string | null;
  lowest_price_30d: string | null;
  status: string;
  created_at: string;
};

export type OfferPage = { items: Offer[]; total: number };

export type PriceObservation = {
  price: string | null;
  list_price: string | null;
  currency: string;
  availability: Availability;
  source: "discovery" | "refresh" | "manual";
  observed_at: string;
};

export type OfferDetail = Offer & { history: PriceObservation[] };

export type SyncRun = {
  id: string;
  kind: "discovery" | "price_refresh" | "manual_import";
  trigger: "manual" | "schedule";
  status: "running" | "succeeded" | "partial" | "failed" | "skipped";
  search_id: string | null;
  marketplace_account_id: string | null;
  items_found: number;
  items_new: number;
  items_updated: number;
  error_code: string | null;
  error_detail: string | null;
  started_at: string;
  finished_at: string | null;
};

export type DiscoverySearch = {
  id: string;
  marketplace_account_id: string;
  name: string;
  keywords: string | null;
  category_id: string | null;
  max_results: number;
  interval_minutes: number;
  active: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
  created_at: string;
};

// ---------------------------------------------------------------- distribuição

export type ChannelType = "telegram" | "whatsapp_web";

export type Destination = {
  id: string;
  channel_id: string;
  external_id: string;
  name: string;
  active: boolean;
  auto_enabled: boolean;
  min_discount_pct: string | null;
  max_price: string | null;
  marketplaces: MarketplaceCode[] | null;
  keywords: string[] | null;
  posts_per_run: number;
};

export type Channel = {
  id: string;
  type: ChannelType;
  name: string;
  status: "not_configured" | "pending_authorization" | "active" | "error";
  status_detail: string | null;
  external_id: string | null;
  unofficial: boolean;
  created_at: string;
  destinations: Destination[];
};

export type WhatsAppStatus = {
  state: "disconnected" | "waiting_qr" | "connecting" | "connected";
  qr: string | null;
  number: string | null;
  status: Channel["status"];
};

export type WhatsAppGroup = { jid: string; name: string; participants: number; is_admin: boolean };

export type DispatchSettings = {
  test_mode: boolean;
  window_start: string;
  window_end: string;
  timezone: string;
  daily_limit: number;
  min_interval_seconds: number;
  repeat_after_days: number;
  message_template: string;
};

export type PublicationStatus = "simulated" | "sent" | "failed" | "blocked";

export type Publication = {
  id: string;
  offer_id: string | null;
  channel_id: string | null;
  destination_id: string | null;
  status: PublicationStatus;
  reason_code: string | null;
  detail: string | null;
  message: string | null;
  link_url: string | null;
  price_at_send: string | null;
  trigger: "manual" | "schedule";
  created_at: string;
};

export type Preview = {
  ok: boolean;
  reason_code: string | null;
  detail: string | null;
  whatsapp: string | null;
  telegram_html: string | null;
  link: string | null;
  test_mode: boolean;
};

export type DispatchResult = {
  destination_id: string;
  status: PublicationStatus;
  reason_code: string | null;
  detail: string | null;
};
