"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { RequirePermission } from "@/components/app-shell";
import { DispatchPanel } from "@/components/dispatch-panel";
import { Alert, Badge, LoadingBlock, PageHeader, Section, Table, Td, Th } from "@/components/ui";
import {
  AVAILABILITY,
  MARKETPLACE_LABELS,
  PRICE_STATUS,
  REFERENCE_SOURCE,
  formatDateTime,
  formatMoney,
} from "@/lib/format";
import type { OfferDetail } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const SOURCE_LABELS = { discovery: "Captura", refresh: "Atualização", manual: "Manual" };

export default function ProductDetailPage() {
  return (
    <RequirePermission permission="products:read">
      <ProductDetail />
    </RequirePermission>
  );
}

function ProductDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: o, error, loading } = useResource<OfferDetail>(`/products/${id}`);

  if (loading && !o) return <LoadingBlock />;
  if (error) return <Alert>{error}</Alert>;
  if (!o) return null;
  const ps = PRICE_STATUS[o.price_status];
  const av = AVAILABILITY[o.availability];

  return (
    <>
      <p className="mb-2 text-sm">
        <Link href="/produtos" className="text-ink-muted hover:underline">
          ← Produtos
        </Link>
      </p>
      <PageHeader
        title={o.title}
        description={`${MARKETPLACE_LABELS[o.marketplace]} · ${o.external_id}`}
      />

      <Section title="Preço atual">
        <dl className="grid gap-x-8 gap-y-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-ink-muted">Preço</dt>
            <dd className="text-lg font-semibold tabular-nums">
              {formatMoney(o.current_price, o.currency)}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Status do preço</dt>
            <dd>
              <Badge tone={ps.tone}>{ps.label}</Badge>
              <p className="mt-1 text-xs text-ink-muted">{ps.hint}</p>
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Disponibilidade</dt>
            <dd>
              <Badge tone={av.tone}>{av.label}</Badge>
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Desconto validado</dt>
            <dd>
              {o.discount_pct && o.reference_price_source ? (
                <>
                  <span className="font-medium">−{Number(o.discount_pct).toFixed(1)}%</span>{" "}
                  <span className="text-ink-muted">
                    sobre {formatMoney(o.reference_price, o.currency)} (
                    {REFERENCE_SOURCE[o.reference_price_source]})
                  </span>
                </>
              ) : (
                <span className="text-ink-muted">
                  Nenhum. Desconto só é exibido com referência comprovada.
                </span>
              )}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Menor preço em 30 dias</dt>
            <dd className="tabular-nums">{formatMoney(o.lowest_price_30d, o.currency)}</dd>
          </div>
          <div>
            <dt className="text-ink-muted">Verificado em</dt>
            <dd>
              {formatDateTime(o.price_checked_at)}{" "}
              {!o.price_fresh && <Badge tone="warning">Desatualizado</Badge>}
            </dd>
          </div>
        </dl>
        {o.product_url && (
          <p className="mt-4 text-sm">
            <a
              href={o.product_url}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="text-brand-700 hover:underline"
            >
              Abrir no {MARKETPLACE_LABELS[o.marketplace]} ↗
            </a>
          </p>
        )}
      </Section>

      <DispatchPanel offerId={o.id} />

      <Section
        title="Histórico de preços"
        description="Cada leitura feita pela plataforma. Nenhum valor é estimado."
      >
        <Table>
          <thead>
            <tr>
              <Th>Quando</Th>
              <Th className="text-right">Preço</Th>
              <Th className="text-right">Preço de lista (API)</Th>
              <Th>Disponibilidade</Th>
              <Th>Origem</Th>
            </tr>
          </thead>
          <tbody>
            {o.history.map((h, i) => (
              <tr key={`${h.observed_at}-${i}`}>
                <Td className="whitespace-nowrap text-ink-muted">
                  {formatDateTime(h.observed_at)}
                </Td>
                <Td className="text-right tabular-nums">{formatMoney(h.price, h.currency)}</Td>
                <Td className="text-right tabular-nums text-ink-muted">
                  {formatMoney(h.list_price, h.currency)}
                </Td>
                <Td>{AVAILABILITY[h.availability].label}</Td>
                <Td className="text-ink-muted">{SOURCE_LABELS[h.source]}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      </Section>
    </>
  );
}
