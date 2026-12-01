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
import { ROLE_LABELS, assignableRoles, canManage, formatDateTime } from "@/lib/format";
import type { Invitation, InvitationCreated, Member, RoleCode } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function TeamPage() {
  return (
    <RequirePermission permission="members:read">
      <Team />
    </RequirePermission>
  );
}

function errMsg(e: unknown): string {
  return e instanceof ApiError ? e.message : "Não foi possível concluir a ação.";
}

function Team() {
  const { me, can } = useAuth();
  const members = useResource<Member[]>("/tenant/members");
  const invitations = useResource<Invitation[]>("/tenant/invitations");
  const [actionError, setActionError] = useState<string | null>(null);

  if (!me) return null;
  const myRole = me.role;
  const roles = assignableRoles(myRole);

  async function patchMember(id: string, body: { role?: RoleCode; status?: Member["status"] }) {
    setActionError(null);
    try {
      await api(`/tenant/members/${id}`, { method: "PATCH", body });
      await members.reload();
    } catch (e) {
      setActionError(errMsg(e));
    }
  }

  return (
    <>
      <PageHeader
        title="Equipe"
        description="Quem tem acesso a esta organização e com qual papel."
      />

      {can("members:invite") && (
        <InviteForm
          roles={roles}
          onCreated={async () => {
            await Promise.all([invitations.reload(), members.reload()]);
          }}
        />
      )}

      <Section title="Membros">
        {actionError && (
          <div className="mb-3">
            <Alert>{actionError}</Alert>
          </div>
        )}
        {members.loading && !members.data ? (
          <LoadingBlock />
        ) : members.error ? (
          <Alert>{members.error}</Alert>
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Nome</Th>
                <Th>Papel</Th>
                <Th>Status</Th>
                <Th>Último acesso</Th>
                <Th className="text-right">Ações</Th>
              </tr>
            </thead>
            <tbody>
              {members.data?.map((m) => {
                const isSelf = m.user_id === me.user_id;
                const manageable = !isSelf && canManage(myRole, m.role);
                return (
                  <tr key={m.id}>
                    <Td>
                      <p className="font-medium">
                        {m.full_name} {isSelf && <span className="text-ink-muted">(você)</span>}
                      </p>
                      <p className="text-xs text-ink-muted">{m.email}</p>
                    </Td>
                    <Td>
                      {manageable && can("members:update") ? (
                        <Select
                          aria-label={`Papel de ${m.full_name}`}
                          className="h-8 w-40"
                          value={m.role}
                          onChange={(e) => patchMember(m.id, { role: e.target.value as RoleCode })}
                        >
                          {[...new Set([m.role, ...roles])].map((r) => (
                            <option key={r} value={r} disabled={!roles.includes(r)}>
                              {ROLE_LABELS[r]}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        ROLE_LABELS[m.role]
                      )}
                    </Td>
                    <Td>
                      {m.status === "active" ? (
                        <Badge tone="ok">Ativo</Badge>
                      ) : (
                        <Badge tone="warning">Desativado</Badge>
                      )}
                    </Td>
                    <Td className="text-ink-muted">{formatDateTime(m.last_login_at)}</Td>
                    <Td className="text-right">
                      {manageable && (
                        <div className="flex justify-end gap-2">
                          {can("members:update") &&
                            (m.status === "active" ? (
                              <ConfirmButton
                                title="Desativar membro"
                                description={`${m.full_name} perderá o acesso imediatamente e será desconectado. Você pode reativar depois.`}
                                confirmLabel="Desativar"
                                variant="secondary"
                                onConfirm={async () => {
                                  await api(`/tenant/members/${m.id}`, {
                                    method: "PATCH",
                                    body: { status: "disabled" },
                                  });
                                  await members.reload();
                                }}
                              >
                                Desativar
                              </ConfirmButton>
                            ) : (
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => patchMember(m.id, { status: "active" })}
                              >
                                Reativar
                              </Button>
                            ))}
                          {can("members:remove") && (
                            <ConfirmButton
                              title="Remover membro"
                              description={`${m.full_name} será removido desta organização. Para voltar, precisará de um novo convite.`}
                              confirmLabel="Remover"
                              onConfirm={async () => {
                                await api(`/tenant/members/${m.id}`, { method: "DELETE" });
                                await members.reload();
                              }}
                            >
                              Remover
                            </ConfirmButton>
                          )}
                        </div>
                      )}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Convites pendentes">
        {invitations.loading && !invitations.data ? (
          <LoadingBlock />
        ) : invitations.error ? (
          <Alert>{invitations.error}</Alert>
        ) : !invitations.data?.length ? (
          <EmptyState title="Nenhum convite pendente" />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>E-mail</Th>
                <Th>Papel</Th>
                <Th>Expira em</Th>
                <Th className="text-right">Ações</Th>
              </tr>
            </thead>
            <tbody>
              {invitations.data.map((inv) => (
                <tr key={inv.id}>
                  <Td>{inv.email}</Td>
                  <Td>{ROLE_LABELS[inv.role]}</Td>
                  <Td className="text-ink-muted">{formatDateTime(inv.expires_at)}</Td>
                  <Td className="text-right">
                    {can("members:invite") && (
                      <ConfirmButton
                        title="Revogar convite"
                        description={`O link enviado para ${inv.email} deixará de funcionar.`}
                        confirmLabel="Revogar"
                        onConfirm={async () => {
                          await api(`/tenant/invitations/${inv.id}`, { method: "DELETE" });
                          await invitations.reload();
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

function InviteForm({ roles, onCreated }: { roles: RoleCode[]; onCreated: () => Promise<void> }) {
  const defaultRole: RoleCode = roles.includes("operator") ? "operator" : roles[roles.length - 1];
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<RoleCode>(defaultRole);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [link, setLink] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setLink(null);
    try {
      const inv = await api<InvitationCreated>("/tenant/invitations", {
        method: "POST",
        body: { email, role },
      });
      setLink(`${window.location.origin}/convite#token=${encodeURIComponent(inv.token)}`);
      setEmail("");
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      title="Convidar pessoa"
      description="Gera um link de convite válido por 72 horas. Envie-o à pessoa por um canal seguro."
    >
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <div className="min-w-64 flex-1">
          <Field label="E-mail" htmlFor="invite-email">
            <Input
              id="invite-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
        </div>
        <div className="w-44">
          <Field label="Papel" htmlFor="invite-role">
            <Select
              id="invite-role"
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
        <Button type="submit" loading={busy}>
          Gerar convite
        </Button>
      </form>
      <div className="mt-3 space-y-3">
        {error && <Alert>{error}</Alert>}
        {link && <OneTimeSecret label="Link de convite" value={link} />}
      </div>
    </Section>
  );
}
