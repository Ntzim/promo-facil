"use client";

import Link from "next/link";
import { useState } from "react";

import { Alert, Badge, Button, LoadingBlock, Section } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { CHANNEL_LABELS, PUBLICATION_STATUS } from "@/lib/format";
import type { Channel, DispatchResult, Preview } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

/** Prévia da mensagem e disparo manual de uma oferta para destinos escolhidos. */
export function DispatchPanel({ offerId }: { offerId: string }) {
  const { can } = useAuth();
  const preview = useResource<Preview>(`/publications/preview/${offerId}`);
  const channels = useResource<Channel[]>("/channels");
  const [selected, setSelected] = useState<string[]>([]);
  const [respect, setRespect] = useState(true);
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<DispatchResult[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const dests = (channels.data ?? []).flatMap((c) =>
    c.destinations.filter((d) => d.active).map((d) => ({ ...d, channel: c })),
  );
  const names = new Map(dests.map((d) => [d.id, `${d.name} · ${d.channel.name}`]));

  async function send() {
    setBusy(true);
    setError(null);
    setResults(null);
    try {
      const r = await api<{ results: DispatchResult[] }>("/publications/dispatch", {
        method: "POST",
        body: { offer_id: offerId, destination_ids: selected, respect_limits: respect },
      });
      setResults(r.results);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Falha ao divulgar.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      title="Divulgar"
      description="Prévia exata da mensagem e envio para os destinos escolhidos."
    >
      {preview.loading && !preview.data ? (
        <LoadingBlock />
      ) : preview.error ? (
        <Alert>{preview.error}</Alert>
      ) : preview.data && !preview.data.ok ? (
        <Alert tone="warning">
          <strong>Esta oferta não pode ser divulgada agora:</strong> {preview.data.detail}
        </Alert>
      ) : (
        preview.data && (
          <div className="space-y-4">
            {preview.data.test_mode && (
              <Alert tone="info">
                Modo teste ligado: o envio será <strong>simulado</strong>. Desligue em{" "}
                <Link href="/configuracoes/envio" className="underline">
                  Envio
                </Link>
                .
              </Alert>
            )}
            <pre className="max-w-xl whitespace-pre-wrap rounded-lg bg-[#e7f8d9] p-3 text-sm text-ink shadow-sm">
              {preview.data.whatsapp}
            </pre>

            {can("publications:dispatch") &&
              (dests.length === 0 ? (
                <Alert tone="info">
                  Nenhum destino ativo. Conecte um canal em{" "}
                  <Link href="/canais" className="underline">
                    Canais
                  </Link>
                  .
                </Alert>
              ) : (
                <div className="space-y-3">
                  <div className="space-y-1">
                    {dests.map((d) => (
                      <label key={d.id} className="flex items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          checked={selected.includes(d.id)}
                          onChange={(e) =>
                            setSelected((s) =>
                              e.target.checked ? [...s, d.id] : s.filter((x) => x !== d.id),
                            )
                          }
                        />
                        {d.name}{" "}
                        <span className="text-xs text-ink-muted">
                          ({CHANNEL_LABELS[d.channel.type]} · {d.channel.name})
                        </span>
                        {d.channel.status !== "active" && (
                          <Badge tone="warning">canal desconectado</Badge>
                        )}
                      </label>
                    ))}
                  </div>
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={respect}
                      onChange={(e) => setRespect(e.target.checked)}
                    />
                    Respeitar travas (janela, limite diário, intervalo, repetição)
                  </label>
                  <Button disabled={!selected.length} loading={busy} onClick={send}>
                    {preview.data.test_mode ? "Simular envio" : "Enviar agora"}
                  </Button>
                </div>
              ))}
            {error && <Alert>{error}</Alert>}
            {results && (
              <ul className="space-y-1 text-sm">
                {results.map((r) => {
                  const st = PUBLICATION_STATUS[r.status];
                  return (
                    <li key={r.destination_id}>
                      <Badge tone={st.tone}>{st.label}</Badge> {names.get(r.destination_id)}
                      {r.detail && r.status !== "sent" && (
                        <span className="text-ink-muted"> — {r.detail}</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )
      )}
    </Section>
  );
}
