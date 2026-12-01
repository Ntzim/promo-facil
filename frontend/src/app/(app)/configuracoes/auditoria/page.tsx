"use client";

import { useState } from "react";

import { RequirePermission } from "@/components/app-shell";
import {
  Alert,
  Button,
  EmptyState,
  LoadingBlock,
  PageHeader,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { auditLabel, formatDateTime } from "@/lib/format";
import type { AuditEntry, Member } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const PAGE = 50;

export default function AuditPage() {
  return (
    <RequirePermission permission="audit:read">
      <Audit />
    </RequirePermission>
  );
}

const ACTOR_TYPES: Record<string, string> = {
  service_token: "Token de API",
  system: "Sistema",
  anonymous: "Anônimo",
};

function Audit() {
  const first = useResource<AuditEntry[]>(`/tenant/audit-logs?limit=${PAGE}`);
  const members = useResource<Member[]>("/tenant/members");
  const [more, setMore] = useState<AuditEntry[]>([]);
  const [hasMore, setHasMore] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const entries = [...(first.data ?? []), ...more];
  const names = new Map(members.data?.map((m) => [m.user_id, m.full_name]) ?? []);

  async function loadMore() {
    const last = entries[entries.length - 1];
    if (!last) return;
    setLoadingMore(true);
    try {
      const page = await api<AuditEntry[]>(
        `/tenant/audit-logs?limit=${PAGE}&before=${encodeURIComponent(last.created_at)}`,
      );
      setMore((m) => [...m, ...page]);
      setHasMore(page.length === PAGE);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Falha ao carregar mais eventos.");
    } finally {
      setLoadingMore(false);
    }
  }

  function actor(e: AuditEntry): string {
    if (e.actor_type === "user") return (e.actor_id && names.get(e.actor_id)) || "Usuário removido";
    return ACTOR_TYPES[e.actor_type] ?? e.actor_type;
  }

  return (
    <>
      <PageHeader
        title="Auditoria"
        description="Registro imutável das ações importantes nesta organização."
      />
      {first.loading && !first.data ? (
        <LoadingBlock />
      ) : first.error ? (
        <Alert>{first.error}</Alert>
      ) : !entries.length ? (
        <EmptyState title="Nenhum evento registrado" />
      ) : (
        <>
          <Table>
            <thead>
              <tr>
                <Th>Quando</Th>
                <Th>Quem</Th>
                <Th>Ação</Th>
                <Th>Detalhes</Th>
              </tr>
            </thead>
            <tbody>
              {entries.map((e) => (
                <tr key={e.id}>
                  <Td className="whitespace-nowrap text-ink-muted">
                    {formatDateTime(e.created_at)}
                  </Td>
                  <Td>{actor(e)}</Td>
                  <Td>{auditLabel(e.action)}</Td>
                  <Td className="text-xs text-ink-muted">
                    {Object.entries(e.details)
                      .map(([k, v]) => `${k}: ${String(v)}`)
                      .join(" · ") || "—"}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          {error && (
            <div className="mt-3">
              <Alert>{error}</Alert>
            </div>
          )}
          {hasMore && (first.data?.length ?? 0) === PAGE && (
            <div className="mt-4">
              <Button variant="secondary" onClick={loadMore} loading={loadingMore}>
                Carregar mais
              </Button>
            </div>
          )}
        </>
      )}
    </>
  );
}
