import type { Availability, IntegrationStatus, MarketplaceCode, RoleCode, SyncRun } from "./types";

export const ROLE_LABELS: Record<RoleCode, string> = {
  owner: "Proprietário",
  admin: "Administrador",
  operator: "Operador",
  viewer: "Leitor",
};

export const ROLE_RANK: Record<RoleCode, number> = {
  owner: 100,
  admin: 80,
  operator: 50,
  viewer: 10,
};

/** Papéis que o usuário atual pode atribuir (espelha app/services/access.py). */
export function assignableRoles(actor: RoleCode): RoleCode[] {
  return (Object.keys(ROLE_RANK) as RoleCode[]).filter(
    (r) => actor === "owner" || ROLE_RANK[r] < ROLE_RANK[actor],
  );
}

export function canManage(actor: RoleCode, target: RoleCode): boolean {
  return actor === "owner" || ROLE_RANK[target] < ROLE_RANK[actor];
}

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "short",
  timeZone: "America/Sao_Paulo",
});

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : dateTime.format(d);
}

export function formatBRL(value: string | number): string {
  const n = typeof value === "string" ? Number(value) : value;
  return new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" }).format(n);
}

const AUDIT_LABELS: Record<string, string> = {
  "auth.login_succeeded": "Login realizado",
  "auth.login_failed": "Falha de login",
  "auth.logout": "Logout",
  "auth.refresh_reuse_detected": "Reuso de sessão detectado (sessão encerrada)",
  "tenant.registered": "Organização criada",
  "tenant.updated": "Organização alterada",
  "member.updated": "Membro alterado",
  "member.removed": "Membro removido",
  "invitation.created": "Convite criado",
  "invitation.accepted": "Convite aceito",
  "invitation.revoked": "Convite revogado",
  "service_token.created": "Token de serviço criado",
  "service_token.revoked": "Token de serviço revogado",
  "marketplace_account.created": "Conta de marketplace adicionada",
  "marketplace_account.updated": "Conta de marketplace alterada",
  "marketplace_account.deleted": "Conta de marketplace removida",
  "marketplace_account.authorized": "Conta de marketplace autorizada",
  "marketplace_account.checked": "Conexão com marketplace testada (OK)",
  "marketplace_account.check_failed": "Teste de conexão com marketplace falhou",
  "product.imported": "Produto adicionado manualmente",
  "product.imported_from_page": "Produto lido da página da loja",
  "marketplace_account.tag_updated": "Tag de afiliado alterada",
  "channel.created": "Canal conectado",
  "channel.deleted": "Canal removido",
  "channel.destination_added": "Destino adicionado",
  "dispatch_settings.updated": "Configurações de envio alteradas",
};

export function auditLabel(action: string): string {
  return AUDIT_LABELS[action] ?? action;
}

// ---------------------------------------------------------------- Sprint 2: catálogo

export const MARKETPLACE_LABELS: Record<MarketplaceCode, string> = {
  amazon: "Amazon",
  mercadolivre: "Mercado Livre",
};

export type Tone = "neutral" | "ok" | "error" | "warning";

export const INTEGRATION_STATUS: Record<IntegrationStatus, { label: string; tone: Tone }> = {
  not_configured: { label: "Não configurada", tone: "neutral" },
  pending_authorization: { label: "Aguardando autorização", tone: "warning" },
  unverified: { label: "Não testada", tone: "warning" },
  active: { label: "Ativa", tone: "ok" },
  degraded: { label: "Parcial", tone: "warning" },
  credentials_expired: { label: "Credencial expirada", tone: "error" },
  error: { label: "Com erro", tone: "error" },
};

export const AVAILABILITY: Record<Availability, { label: string; tone: Tone }> = {
  in_stock: { label: "Disponível", tone: "ok" },
  out_of_stock: { label: "Indisponível", tone: "error" },
  unknown: { label: "Desconhecida", tone: "neutral" },
};

export const PRICE_STATUS: Record<string, { label: string; tone: Tone; hint: string }> = {
  unverified: {
    label: "A confirmar",
    tone: "neutral",
    hint: "Primeira leitura: precisa de uma segunda leitura consistente.",
  },
  confirmed: { label: "Confirmado", tone: "ok", hint: "Consistente com a leitura anterior." },
  needs_review: {
    label: "Revisar",
    tone: "warning",
    hint: "Variação brusca em relação à leitura anterior; aguardando confirmação.",
  },
};

export const REFERENCE_SOURCE: Record<string, string> = {
  observed_median_30d: "mediana dos preços observados em 30 dias",
  api_list_price: "preço de lista informado pelo marketplace",
};

export const RUN_STATUS: Record<SyncRun["status"], { label: string; tone: Tone }> = {
  running: { label: "Em execução", tone: "neutral" },
  succeeded: { label: "Concluída", tone: "ok" },
  partial: { label: "Parcial", tone: "warning" },
  failed: { label: "Falhou", tone: "error" },
  skipped: { label: "Não executada", tone: "neutral" },
};

export const RUN_KIND: Record<SyncRun["kind"], string> = {
  discovery: "Captura",
  price_refresh: "Atualização de preços",
  manual_import: "Importação manual",
};

export function formatMoney(value: string | null | undefined, currency = "BRL"): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat("pt-BR", { style: "currency", currency }).format(Number(value));
}

export function formatInterval(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440} dia(s)`;
  if (minutes % 60 === 0) return `${minutes / 60} h`;
  return `${minutes} min`;
}

// ---------------------------------------------------------------- distribuição

export const CHANNEL_LABELS: Record<string, string> = {
  telegram: "Telegram",
  whatsapp_web: "WhatsApp (QR, não oficial)",
};

export const CHANNEL_STATUS: Record<string, { label: string; tone: Tone }> = {
  not_configured: { label: "Não configurado", tone: "neutral" },
  pending_authorization: { label: "Aguardando conexão", tone: "warning" },
  active: { label: "Conectado", tone: "ok" },
  error: { label: "Com erro", tone: "error" },
};

export const PUBLICATION_STATUS: Record<string, { label: string; tone: Tone }> = {
  sent: { label: "Enviada", tone: "ok" },
  simulated: { label: "Simulada (modo teste)", tone: "neutral" },
  blocked: { label: "Barrada", tone: "warning" },
  failed: { label: "Falhou", tone: "error" },
};
