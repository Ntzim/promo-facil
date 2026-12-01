"use client";

import { useState } from "react";

import { RequirePermission } from "@/components/app-shell";
import {
  Alert,
  Button,
  Field,
  Input,
  LoadingBlock,
  PageHeader,
  Section,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatBRL, formatDateTime } from "@/lib/format";
import type { Tenant } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const LIMIT_LABELS: Record<string, string> = {
  users: "Usuários",
  channels: "Canais",
  campaigns: "Campanhas",
  posts_per_day: "Publicações por dia",
  service_tokens: "Tokens de API",
};

const STATUS_LABELS: Record<string, string> = {
  trialing: "Avaliação",
  active: "Ativa",
  past_due: "Pagamento pendente",
  cancelled: "Cancelada",
};

export default function OrganizationPage() {
  return (
    <RequirePermission permission="tenant:read">
      <Organization />
    </RequirePermission>
  );
}

function Organization() {
  const { data: tenant, error, loading, reload } = useResource<Tenant>("/tenant");

  if (loading && !tenant) return <LoadingBlock />;
  if (error) return <Alert>{error}</Alert>;
  if (!tenant) return null;

  return (
    <>
      <PageHeader
        title="Organização"
        description={`Criada em ${formatDateTime(tenant.created_at)}`}
      />
      <Section title="Dados">
        {/* key: remonta o formulário com o valor salvo quando os dados mudam */}
        <TenantForm key={`${tenant.id}:${tenant.name}`} tenant={tenant} onSaved={reload} />
      </Section>
      <PlanSection tenant={tenant} />
    </>
  );
}

function TenantForm({ tenant, onSaved }: { tenant: Tenant; onSaved: () => Promise<void> }) {
  const { can, reload: reloadMe } = useAuth();
  const [name, setName] = useState(tenant.name);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaveMsg(null);
    try {
      await api<Tenant>("/tenant", { method: "PATCH", body: { name } });
      await Promise.all([onSaved(), reloadMe()]);
      setSaveMsg({ tone: "success", text: "Alterações salvas." });
    } catch (err) {
      setSaveMsg({
        tone: "error",
        text: err instanceof ApiError ? err.message : "Falha ao salvar.",
      });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="max-w-md space-y-4">
      {saveMsg && <Alert tone={saveMsg.tone}>{saveMsg.text}</Alert>}
      <Field label="Nome" htmlFor="tenant-name">
        <Input
          id="tenant-name"
          required
          minLength={2}
          maxLength={120}
          value={name}
          disabled={!can("tenant:update")}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      <Field label="Identificador" htmlFor="tenant-slug" hint="Não pode ser alterado.">
        <Input id="tenant-slug" value={tenant.slug} disabled readOnly />
      </Field>
      {can("tenant:update") && (
        <Button type="submit" loading={saving} disabled={name.trim() === tenant.name}>
          Salvar
        </Button>
      )}
    </form>
  );
}

function PlanSection({ tenant }: { tenant: Tenant }) {
  return (
    <Section
      title="Plano"
      description="Cobrança ainda não está ativa. Os limites do plano já são aplicados."
    >
      {tenant.plan ? (
        <>
          <p className="mb-3 text-sm">
            <span className="font-medium">{tenant.plan.name}</span> ·{" "}
            {formatBRL(tenant.plan.price_brl)}/mês ·{" "}
            {STATUS_LABELS[tenant.plan.status] ?? tenant.plan.status}
          </p>
          <Table>
            <thead>
              <tr>
                <Th>Recurso</Th>
                <Th className="text-right">Limite</Th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(tenant.plan.limits).map(([k, v]) => (
                <tr key={k}>
                  <Td>{LIMIT_LABELS[k] ?? k}</Td>
                  <Td className="text-right tabular-nums">{v ?? "Ilimitado"}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </>
      ) : (
        <Alert tone="warning">Nenhuma assinatura ativa.</Alert>
      )}
    </Section>
  );
}
