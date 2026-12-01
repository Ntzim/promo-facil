"use client";

import {
  Alert,
  Badge,
  Button,
  LoadingBlock,
  PageHeader,
  Section,
  Table,
  Td,
  Th,
} from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { formatDateTime } from "@/lib/format";
import type { Health } from "@/lib/types";
import { useCallback, useEffect, useState } from "react";

const COMPONENT_LABELS: Record<string, string> = {
  database: "Banco de dados",
  redis: "Cache e filas (Redis)",
};

async function fetchHealth(): Promise<Health | null> {
  try {
    const res = await fetch("/api/v1/health/ready", { cache: "no-store" });
    return (await res.json()) as Health;
  } catch {
    return null;
  }
}

/**
 * Visão geral. Nesta fase mostra a saúde da infraestrutura. Os indicadores de negócio
 * (produtos, ofertas, publicações, comissões) entram aqui conforme os módulos forem entregues.
 */
export default function OverviewPage() {
  const { me } = useAuth();
  const [health, setHealth] = useState<Health | null>(null);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // /health/ready responde 503 quando algo falha, com o mesmo corpo: tratamos os dois.
  const apply = useCallback((result: Health | null) => {
    setHealth(result);
    setError(result ? null : "Não foi possível contatar a API.");
    setCheckedAt(new Date().toISOString());
    setLoading(false);
  }, []);

  const check = useCallback(async () => {
    setLoading(true);
    apply(await fetchHealth());
  }, [apply]);

  useEffect(() => {
    let cancelled = false;
    fetchHealth().then((h) => !cancelled && apply(h));
    return () => {
      cancelled = true;
    };
  }, [apply]);

  return (
    <>
      <PageHeader
        title={`Olá, ${me?.full_name.split(" ")[0] ?? ""}`}
        description={me ? `Organização: ${me.tenant.name}` : undefined}
      />

      <Section
        title="Saúde do sistema"
        description="Estado dos serviços dos quais a plataforma depende."
        actions={
          <Button variant="secondary" size="sm" onClick={check} loading={loading}>
            Verificar agora
          </Button>
        }
      >
        {error && <Alert>{error}</Alert>}
        {!health && loading && <LoadingBlock />}
        {health && (
          <>
            <div className="mb-3 flex items-center gap-2 text-sm">
              {health.status === "ok" ? (
                <Badge tone="ok">● Operacional</Badge>
              ) : (
                <Badge tone="error">● Com falhas</Badge>
              )}
              <span className="text-ink-muted">
                Última verificação: {formatDateTime(checkedAt)}
              </span>
            </div>
            <Table>
              <thead>
                <tr>
                  <Th>Componente</Th>
                  <Th>Status</Th>
                  <Th className="text-right">Latência</Th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(health.components).map(([name, c]) => (
                  <tr key={name}>
                    <Td>{COMPONENT_LABELS[name] ?? name}</Td>
                    <Td>
                      {c.status === "ok" ? (
                        <Badge tone="ok">OK</Badge>
                      ) : (
                        <Badge tone="error">Falha{c.detail ? `: ${c.detail}` : ""}</Badge>
                      )}
                    </Td>
                    <Td className="text-right tabular-nums">{c.latency_ms.toFixed(0)} ms</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </>
        )}
      </Section>

      <Section title="Próximas etapas">
        <Alert tone="info">
          Marketplaces, ofertas, canais e métricas de vendas ainda não estão disponíveis. Eles
          aparecerão no menu à medida que forem entregues (ver roadmap). Nenhum dado de negócio é
          exibido antes de existir de verdade.
        </Alert>
      </Section>
    </>
  );
}
