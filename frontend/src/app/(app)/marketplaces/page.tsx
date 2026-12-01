"use client";

import { Suspense, use, useState } from "react";
import { browser } from "react-dom";

import { RequirePermission } from "@/components/app-shell";
import {
  Alert,
  Badge,
  Button,
  ConfirmButton,
  EmptyState,
  Field,
  Input,
  LoadingBlock,
  PageHeader,
  Section,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { INTEGRATION_STATUS, MARKETPLACE_LABELS, formatDateTime } from "@/lib/format";
import type { MarketplaceAccount, MarketplaceCode, MarketplaceInfo } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function MarketplacesPage() {
  return (
    <RequirePermission permission="products:read">
      <Marketplaces />
    </RequirePermission>
  );
}

function errMsg(e: unknown) {
  return e instanceof ApiError ? e.message : "Não foi possível concluir a ação.";
}

const OAUTH_ERRORS: Record<string, string> = {
  estado_invalido: "O link de autorização expirou ou já foi usado. Tente conectar novamente.",
  autorizacao_negada: "A autorização foi cancelada no Mercado Livre.",
  troca_de_codigo: "O Mercado Livre não confirmou a autorização. Tente novamente.",
  conta_removida: "A conta foi removida antes de concluir a autorização.",
  indisponivel: "Serviço temporariamente indisponível. Tente novamente.",
};

/** Resultado do retorno do OAuth (?conectado= / ?erro=), lido só no navegador. */
function OAuthResult() {
  use(browser("Parâmetros de retorno do OAuth existem só no navegador."));
  const [params] = useState(() => new URLSearchParams(window.location.search));
  if (params.get("conectado")) {
    return <Alert tone="success">Conta do Mercado Livre conectada com sucesso.</Alert>;
  }
  const err = params.get("erro");
  if (err) return <Alert>{OAUTH_ERRORS[err] ?? "Não foi possível concluir a autorização."}</Alert>;
  return null;
}

function Marketplaces() {
  const { can } = useAuth();
  const infos = useResource<MarketplaceInfo[]>("/marketplaces");
  const accounts = useResource<MarketplaceAccount[]>("/marketplace-accounts");
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const manage = can("marketplaces:manage");

  async function check(id: string) {
    setBusy(id);
    setActionError(null);
    try {
      await api(`/marketplace-accounts/${id}/check`, { method: "POST" });
      await accounts.reload();
    } catch (e) {
      setActionError(errMsg(e));
    } finally {
      setBusy(null);
    }
  }

  async function authorize(id: string) {
    setBusy(id);
    setActionError(null);
    try {
      const { authorization_url } = await api<{ authorization_url: string }>(
        `/marketplace-accounts/${id}/oauth/start`,
        { method: "POST" },
      );
      window.location.assign(authorization_url);
    } catch (e) {
      setActionError(errMsg(e));
      setBusy(null);
    }
  }

  if ((infos.loading && !infos.data) || (accounts.loading && !accounts.data)) {
    return <LoadingBlock />;
  }
  if (infos.error || accounts.error) return <Alert>{infos.error ?? accounts.error}</Alert>;

  return (
    <>
      <PageHeader
        title="Marketplaces"
        description="Contas usadas para buscar produtos e consultar preços pelas APIs oficiais."
      />
      <div className="mb-4 space-y-3">
        <Suspense fallback={null}>
          <OAuthResult />
        </Suspense>
        {actionError && <Alert>{actionError}</Alert>}
      </div>

      {infos.data?.map((info) => {
        const list = accounts.data?.filter((a) => a.marketplace === info.code) ?? [];
        return (
          <Section key={info.code} title={info.name}>
            <div className="mb-3 space-y-2">
              {!info.verified_live && (
                <Alert tone="warning">
                  Integração implementada, mas ainda{" "}
                  <strong>não validada com credenciais reais</strong>. O primeiro teste de conexão
                  confirma se está tudo certo.
                </Alert>
              )}
              {!info.platform_configured && (
                <Alert tone="info">
                  O app do {info.name} da plataforma ainda não foi configurado pelo administrador do
                  servidor. Contas podem ser criadas, mas não autorizadas.
                </Alert>
              )}
              <ul className="list-inside list-disc text-sm text-ink-muted">
                {info.notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </div>

            {list.length === 0 ? (
              <EmptyState title={`Nenhuma conta ${info.name}`}>
                {manage ? "Adicione uma conta abaixo." : "Peça a um administrador para conectar."}
              </EmptyState>
            ) : (
              <Table>
                <thead>
                  <tr>
                    <Th>Conta</Th>
                    <Th>Status</Th>
                    <Th>Última verificação</Th>
                    <Th className="text-right">Ações</Th>
                  </tr>
                </thead>
                <tbody>
                  {list.map((a) => {
                    const st = INTEGRATION_STATUS[a.status];
                    return (
                      <tr key={a.id}>
                        <Td>
                          <p className="font-medium">{a.label}</p>
                          {a.affiliate_tag ? (
                            <p className="text-xs text-ink-muted">Tag: {a.affiliate_tag}</p>
                          ) : (
                            <p className="text-xs text-warn-800">
                              Sem tag de afiliado: envios serão barrados
                            </p>
                          )}
                          {manage && <TagEditor account={a} onSaved={accounts.reload} />}
                        </Td>
                        <Td>
                          <Badge tone={st.tone}>{st.label}</Badge>
                          {a.status_detail && (
                            <p className="mt-1 max-w-sm text-xs text-ink-muted">
                              {a.status_detail}
                            </p>
                          )}
                        </Td>
                        <Td className="text-ink-muted">{formatDateTime(a.last_checked_at)}</Td>
                        <Td className="text-right">
                          {manage && (
                            <div className="flex justify-end gap-2">
                              {a.marketplace === "mercadolivre" && info.platform_configured && (
                                <Button
                                  size="sm"
                                  variant={a.has_credentials ? "secondary" : "primary"}
                                  loading={busy === a.id}
                                  onClick={() => authorize(a.id)}
                                >
                                  {a.has_credentials ? "Reautorizar" : "Autorizar"}
                                </Button>
                              )}
                              {a.has_credentials && (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  loading={busy === a.id}
                                  onClick={() => check(a.id)}
                                >
                                  Testar conexão
                                </Button>
                              )}
                              <ConfirmButton
                                title="Remover conta"
                                description={`A conta "${a.label}" e suas buscas de captura serão removidas. Os produtos já capturados continuam no catálogo.`}
                                confirmLabel="Remover"
                                onConfirm={async () => {
                                  await api(`/marketplace-accounts/${a.id}`, { method: "DELETE" });
                                  await accounts.reload();
                                }}
                              >
                                Remover
                              </ConfirmButton>
                            </div>
                          )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
            )}

            {manage && (
              <div className="mt-4">
                {info.code === "amazon" ? (
                  <AmazonForm onCreated={accounts.reload} />
                ) : (
                  <SimpleAccountForm marketplace={info.code} onCreated={accounts.reload} />
                )}
              </div>
            )}
          </Section>
        );
      })}
    </>
  );
}

function AmazonForm({ onCreated }: { onCreated: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({
    label: "",
    partner_tag: "",
    credential_id: "",
    credential_secret: "",
    version: "3.1",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set =
    (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/marketplace-accounts/amazon", { method: "POST", body: form });
      setForm({
        label: "",
        partner_tag: "",
        credential_id: "",
        credential_secret: "",
        version: "3.1",
      });
      setOpen(false);
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <Button variant="secondary" onClick={() => setOpen(true)}>
        Adicionar conta Amazon
      </Button>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-4 rounded-md border border-line bg-surface p-4">
      <p className="text-sm text-ink-muted">
        Use as credenciais da <strong>Creators API</strong> geradas no painel do Amazon Associados.
        Elas são cifradas antes de serem salvas e nunca são exibidas de novo.
      </p>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Nome da conta" htmlFor="amz-label">
          <Input
            id="amz-label"
            required
            minLength={2}
            maxLength={60}
            value={form.label}
            onChange={set("label")}
          />
        </Field>
        <Field label="Partner tag (ID de rastreamento)" htmlFor="amz-tag" hint="Ex.: minhaloja-20">
          <Input
            id="amz-tag"
            required
            pattern="[A-Za-z0-9_\-]{3,64}"
            value={form.partner_tag}
            onChange={set("partner_tag")}
          />
        </Field>
        <Field label="Credential ID" htmlFor="amz-id">
          <Input
            id="amz-id"
            required
            autoComplete="off"
            value={form.credential_id}
            onChange={set("credential_id")}
          />
        </Field>
        <Field label="Credential Secret" htmlFor="amz-secret">
          <Input
            id="amz-secret"
            type="password"
            required
            autoComplete="new-password"
            value={form.credential_secret}
            onChange={set("credential_secret")}
          />
        </Field>
        <Field
          label="Versão da credencial"
          htmlFor="amz-version"
          hint="3.1 = América (inclui Brasil)"
        >
          <Select id="amz-version" value={form.version} onChange={set("version")}>
            <option value="3.1">3.1 — América do Norte/Brasil</option>
            <option value="3.2">3.2 — Europa</option>
            <option value="3.3">3.3 — Extremo Oriente</option>
          </Select>
        </Field>
      </div>
      <div className="flex gap-2">
        <Button type="submit" loading={busy}>
          Salvar conta
        </Button>
        <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
          Cancelar
        </Button>
      </div>
    </form>
  );
}

function SimpleAccountForm({
  marketplace,
  onCreated,
}: {
  marketplace: MarketplaceCode;
  onCreated: () => Promise<void>;
}) {
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/marketplace-accounts/${marketplace}`, { method: "POST", body: { label } });
      setLabel("");
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
      <div className="min-w-64">
        <Field
          label={`Nova conta ${MARKETPLACE_LABELS[marketplace]}`}
          htmlFor={`${marketplace}-label`}
        >
          <Input
            id={`${marketplace}-label`}
            required
            minLength={2}
            maxLength={60}
            placeholder="Nome da conta"
            value={label}
            onChange={(e) => setLabel(e.target.value)}
          />
        </Field>
      </div>
      <Button type="submit" variant="secondary" loading={busy}>
        Adicionar
      </Button>
      {error && <Alert>{error}</Alert>}
    </form>
  );
}

function TagEditor({
  account,
  onSaved,
}: {
  account: MarketplaceAccount;
  onSaved: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/marketplace-accounts/${account.id}/affiliate-tag`, {
        method: "PUT",
        body: { affiliate_tag: value.trim() },
      });
      setOpen(false);
      setValue("");
      await onSaved();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        className="mt-1 text-xs text-brand-700 hover:underline"
        onClick={() => setOpen(true)}
      >
        {account.affiliate_tag ? "Trocar tag" : "Definir tag de afiliado"}
      </button>
    );
  }
  return (
    <form onSubmit={save} className="mt-2 flex max-w-md flex-wrap items-end gap-2">
      <div className="min-w-56 flex-1">
        <Field
          label="Tag de afiliado"
          htmlFor={`tag-${account.id}`}
          hint={
            account.marketplace === "mercadolivre"
              ? "usuario:ID ou a URL longa do Gerador de Links (com matt_word e matt_tool)"
              : "Partner tag, ex.: minhaloja-20"
          }
        >
          <Input
            id={`tag-${account.id}`}
            required
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </Field>
      </div>
      <Button type="submit" size="sm" loading={busy}>
        Salvar
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
        Cancelar
      </Button>
      {error && <Alert>{error}</Alert>}
    </form>
  );
}
