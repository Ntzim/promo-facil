"use client";

import { useState } from "react";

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
  OneTimeSecret,
  PageHeader,
  Section,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ROLE_LABELS, assignableRoles, formatDateTime } from "@/lib/format";
import type { RoleCode, ServiceToken, ServiceTokenCreated } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function TokensPage() {
  return (
    <RequirePermission permission="service_tokens:manage">
      <Tokens />
    </RequirePermission>
  );
}

function tokenStatus(t: ServiceToken) {
  if (t.revoked_at) return <Badge>Revogado</Badge>;
  if (t.expires_at && new Date(t.expires_at) <= new Date())
    return <Badge tone="warning">Expirado</Badge>;
  return <Badge tone="ok">Ativo</Badge>;
}

function Tokens() {
  const { me } = useAuth();
  const tokens = useResource<ServiceToken[]>("/tenant/service-tokens");
  const roles = assignableRoles(me?.role ?? "viewer").filter((r) => r !== "owner");
  const [name, setName] = useState("");
  const [role, setRole] = useState<RoleCode>(roles.includes("operator") ? "operator" : roles[0]);
  const [days, setDays] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setCreated(null);
    try {
      const tok = await api<ServiceTokenCreated>("/tenant/service-tokens", {
        method: "POST",
        body: { name, role, expires_in_days: days ? Number(days) : null },
      });
      setCreated(tok.token);
      setName("");
      setDays("");
      await tokens.reload();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Falha ao criar o token.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Tokens de API"
        description="Credenciais para automações (ex.: n8n) acessarem a API em nome desta organização."
      />

      <Section title="Novo token">
        <form onSubmit={create} className="flex flex-wrap items-end gap-3">
          <div className="min-w-56 flex-1">
            <Field label="Nome" htmlFor="token-name">
              <Input
                id="token-name"
                required
                minLength={2}
                maxLength={80}
                placeholder="n8n produção"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
          </div>
          <div className="w-40">
            <Field label="Papel" htmlFor="token-role">
              <Select
                id="token-role"
                value={role}
                onChange={(e) => setRole(e.target.value as RoleCode)}
              >
                {roles.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABELS[r]}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <div className="w-36">
            <Field label="Expira em (dias)" htmlFor="token-days">
              <Input
                id="token-days"
                type="number"
                min={1}
                max={730}
                placeholder="Nunca"
                value={days}
                onChange={(e) => setDays(e.target.value)}
              />
            </Field>
          </div>
          <Button type="submit" loading={busy}>
            Criar token
          </Button>
        </form>
        <div className="mt-3 space-y-3">
          {error && <Alert>{error}</Alert>}
          {created && <OneTimeSecret label="Token criado" value={created} />}
        </div>
      </Section>

      <Section title="Tokens">
        {tokens.loading && !tokens.data ? (
          <LoadingBlock />
        ) : tokens.error ? (
          <Alert>{tokens.error}</Alert>
        ) : !tokens.data?.length ? (
          <EmptyState title="Nenhum token criado">
            Crie um token para conectar o n8n ou outra automação.
          </EmptyState>
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Nome</Th>
                <Th>Papel</Th>
                <Th>Status</Th>
                <Th>Último uso</Th>
                <Th>Expira</Th>
                <Th className="text-right">Ações</Th>
              </tr>
            </thead>
            <tbody>
              {tokens.data.map((t) => (
                <tr key={t.id}>
                  <Td>
                    <p className="font-medium">{t.name}</p>
                    <p className="font-mono text-xs text-ink-muted">…{t.token_prefix}</p>
                  </Td>
                  <Td>{ROLE_LABELS[t.role]}</Td>
                  <Td>{tokenStatus(t)}</Td>
                  <Td className="text-ink-muted">{formatDateTime(t.last_used_at)}</Td>
                  <Td className="text-ink-muted">
                    {t.expires_at ? formatDateTime(t.expires_at) : "Nunca"}
                  </Td>
                  <Td className="text-right">
                    {!t.revoked_at && (
                      <ConfirmButton
                        title="Revogar token"
                        description={`Automações usando "${t.name}" deixarão de funcionar imediatamente.`}
                        confirmLabel="Revogar"
                        onConfirm={async () => {
                          await api(`/tenant/service-tokens/${t.id}`, { method: "DELETE" });
                          await tokens.reload();
                        }}
                      >
                        Revogar
                      </ConfirmButton>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>
    </>
  );
}
