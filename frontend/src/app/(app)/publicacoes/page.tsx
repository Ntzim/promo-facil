"use client";

import Link from "next/link";
import { useState } from "react";

import { RequirePermission } from "@/components/app-shell";
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Field,
  LoadingBlock,
  PageHeader,
  Select,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { PUBLICATION_STATUS, formatDateTime, formatMoney } from "@/lib/format";
import type { Channel, Publication } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function PublicationsPage() {
  return (
    <RequirePermission permission="publications:read">
      <Publications />
    </RequirePermission>
  );
}

function Publications() {
  const [status, setStatus] = useState("");
  const pubs = useResource<Publication[]>(
    `/publications?limit=100${status ? `&status=${status}` : ""}`,
  );
  const channels = useResource<Channel[]>("/channels");
  const [open, setOpen] = useState<string | null>(null);
  const destName = new Map(
    (channels.data ?? []).flatMap((c) =>
      c.destinations.map((d) => [d.id, `${d.name} (${c.name})`] as const),
    ),
  );

  return (
    <>
      <PageHeader
        title="Publicações"
        description="Tudo o que foi enviado, simulado, barrado ou falhou — com o motivo."
        actions={
          <Button variant="secondary" size="sm" onClick={pubs.reload} loading={pubs.loading}>
            Atualizar
          </Button>
        }
      />
      <div className="mb-4 w-56">
        <Field label="Status" htmlFor="st">
          <Select id="st" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">Todos</option>
            <option value="sent">Enviadas</option>
            <option value="simulated">Simuladas</option>
            <option value="blocked">Barradas</option>
            <option value="failed">Falharam</option>
          </Select>
        </Field>
      </div>
      {pubs.loading && !pubs.data ? (
        <LoadingBlock />
      ) : pubs.error ? (
        <Alert>{pubs.error}</Alert>
      ) : !pubs.data?.length ? (
        <EmptyState title="Nenhuma publicação ainda">
          Divulgue uma oferta pela página do{" "}
          <Link href="/produtos" className="underline">
            produto
          </Link>{" "}
          ou ligue o envio automático em{" "}
          <Link href="/canais" className="underline">
            Canais
          </Link>
          .
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Quando</Th>
              <Th>Destino</Th>
              <Th>Status</Th>
              <Th className="text-right">Preço</Th>
              <Th>Motivo</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {pubs.data.map((p) => {
              const st = PUBLICATION_STATUS[p.status];
              return (
                <tr key={p.id} className="align-top">
                  <Td className="whitespace-nowrap text-ink-muted">
                    {formatDateTime(p.created_at)}
                    <p className="text-xs">{p.trigger === "schedule" ? "Piloto" : "Manual"}</p>
                  </Td>
                  <Td>
                    {(p.destination_id && destName.get(p.destination_id)) || "—"}
                    {p.offer_id && (
                      <p className="text-xs">
                        <Link
                          href={`/produtos/${p.offer_id}`}
                          className="text-brand-700 hover:underline"
                        >
                          ver produto
                        </Link>
                      </p>
                    )}
                  </Td>
                  <Td>
                    <Badge tone={st.tone}>{st.label}</Badge>
                  </Td>
                  <Td className="text-right tabular-nums">{formatMoney(p.price_at_send)}</Td>
                  <Td className="max-w-xs text-xs text-ink-muted">{p.detail ?? "—"}</Td>
                  <Td className="text-right">
                    {p.message && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setOpen(open === p.id ? null : p.id)}
                      >
                        {open === p.id ? "Ocultar" : "Mensagem"}
                      </Button>
                    )}
                    {open === p.id && (
                      <pre className="mt-2 max-w-md whitespace-pre-wrap rounded bg-subtle p-2 text-left text-xs">
                        {p.message}
                      </pre>
                    )}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
    </>
  );
}
