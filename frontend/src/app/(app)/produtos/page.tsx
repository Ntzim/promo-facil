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
import {
  AVAILABILITY,
  MARKETPLACE_LABELS,
  PRICE_STATUS,
  REFERENCE_SOURCE,
  formatDateTime,
  formatMoney,
} from "@/lib/format";
import type { MarketplaceAccount, OfferPage, SyncRun, Offer } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const PAGE = 25;

export default function ProductsPage() {
  return (
    <RequirePermission permission="products:read">
      <Products />
    </RequirePermission>
  );
}

function Products() {
  const { can } = useAuth();
  const [q, setQ] = useState("");
  const [filters, setFilters] = useState({
    q: "",
    marketplace: "",
    availability: "",
    with_discount: false,
    sort: "recent",
  });
  const [offset, setOffset] = useState(0);

  const qs = new URLSearchParams({
    limit: String(PAGE),
    offset: String(offset),
    sort: filters.sort,
  });
  if (filters.q) qs.set("q", filters.q);
  if (filters.marketplace) qs.set("marketplace", filters.marketplace);
  if (filters.availability) qs.set("availability", filters.availability);
  if (filters.with_discount) qs.set("with_discount", "true");
  const page = useResource<OfferPage>(`/products?${qs}`);

  function update(patch: Partial<typeof filters>) {
    setFilters((f) => ({ ...f, ...patch }));
    setOffset(0);
  }

  return (
    <>
      <PageHeader
        title="Produtos"
        description="Produtos capturados nas suas contas de marketplace, com preço verificado e histórico."
      />

      {can("products:write") && <ImportForm onImported={page.reload} />}
      {can("products:write") && <PageImportForm onImported={page.reload} />}

      <Section title="Catálogo">
        <form
          className="mb-4 flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            update({ q: q.trim() });
          }}
        >
          <div className="min-w-56 flex-1">
            <Field label="Buscar" htmlFor="q">
              <Input
                id="q"
                placeholder="Título ou código"
                value={q}
                maxLength={100}
                onChange={(e) => setQ(e.target.value)}
              />
            </Field>
          </div>
          <div className="w-40">
            <Field label="Marketplace" htmlFor="mk">
              <Select
                id="mk"
                value={filters.marketplace}
                onChange={(e) => update({ marketplace: e.target.value })}
              >
                <option value="">Todos</option>
                <option value="amazon">Amazon</option>
                <option value="mercadolivre">Mercado Livre</option>
              </Select>
            </Field>
          </div>
          <div className="w-40">
            <Field label="Disponibilidade" htmlFor="av">
              <Select
                id="av"
                value={filters.availability}
                onChange={(e) => update({ availability: e.target.value })}
              >
                <option value="">Todas</option>
                <option value="in_stock">Disponível</option>
                <option value="out_of_stock">Indisponível</option>
                <option value="unknown">Desconhecida</option>
              </Select>
            </Field>
          </div>
          <div className="w-44">
            <Field label="Ordenar por" htmlFor="sort">
              <Select
                id="sort"
                value={filters.sort}
                onChange={(e) => update({ sort: e.target.value })}
              >
                <option value="recent">Mais recentes</option>
                <option value="discount">Maior desconto</option>
                <option value="price_asc">Menor preço</option>
                <option value="price_desc">Maior preço</option>
              </Select>
            </Field>
          </div>
          <label className="flex h-10 items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={filters.with_discount}
              onChange={(e) => update({ with_discount: e.target.checked })}
            />
            Só com desconto validado
          </label>
          <Button type="submit" variant="secondary">
            Filtrar
          </Button>
        </form>

        {page.loading && !page.data ? (
          <LoadingBlock />
        ) : page.error ? (
          <Alert>{page.error}</Alert>
        ) : !page.data?.items.length ? (
          <EmptyState title="Nenhum produto encontrado">
            Conecte um marketplace e crie uma busca em{" "}
            <Link href="/captura" className="underline">
              Captura
            </Link>
            , ou adicione um produto pelo link.
          </EmptyState>
        ) : (
          <>
            <OffersTable items={page.data.items} />
            <div className="mt-3 flex items-center justify-between text-sm text-ink-muted">
              <span>
                {offset + 1}–{offset + page.data.items.length} de {page.data.total}
              </span>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE))}
                >
                  Anterior
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={offset + PAGE >= page.data.total}
                  onClick={() => setOffset(offset + PAGE)}
                >
                  Próxima
                </Button>
              </div>
            </div>
          </>
        )}
      </Section>
    </>
  );
}

function OffersTable({ items }: { items: Offer[] }) {
  return (
    <Table>
      <thead>
        <tr>
          <Th>Produto</Th>
          <Th className="text-right">Preço</Th>
          <Th>Desconto validado</Th>
          <Th>Disponibilidade</Th>
          <Th>Preço</Th>
          <Th>Verificado em</Th>
        </tr>
      </thead>
      <tbody>
        {items.map((o) => {
          const av = AVAILABILITY[o.availability];
          const ps = PRICE_STATUS[o.price_status];
          return (
            <tr key={o.id}>
              <Td>
                <Link href={`/produtos/${o.id}`} className="font-medium hover:underline">
                  {o.title}
                </Link>
                <p className="text-xs text-ink-muted">
                  {MARKETPLACE_LABELS[o.marketplace]} · {o.external_id}
                </p>
              </Td>
              <Td className="whitespace-nowrap text-right tabular-nums">
                {formatMoney(o.current_price, o.currency)}
              </Td>
              <Td>
                {o.discount_pct ? (
                  <span
                    title={
                      o.reference_price_source
                        ? `Referência: ${REFERENCE_SOURCE[o.reference_price_source]}`
                        : undefined
                    }
                  >
                    <Badge tone="ok">−{Number(o.discount_pct).toFixed(0)}%</Badge>
                  </span>
                ) : (
                  <span className="text-ink-faint">—</span>
                )}
              </Td>
              <Td>
                <Badge tone={av.tone}>{av.label}</Badge>
              </Td>
              <Td>
                <span title={ps.hint}>
                  <Badge tone={ps.tone}>{ps.label}</Badge>
                </span>
              </Td>
              <Td className="whitespace-nowrap text-ink-muted">
                {formatDateTime(o.price_checked_at)}
                {!o.price_fresh && o.price_checked_at && (
                  <p className="text-xs text-warn-800">desatualizado</p>
                )}
              </Td>
            </tr>
          );
        })}
      </tbody>
    </Table>
  );
}

function ImportForm({ onImported }: { onImported: () => Promise<void> }) {
  const accounts = useResource<MarketplaceAccount[]>("/marketplace-accounts");
  const [accountId, setAccountId] = useState("");
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "success" | "error" | "warning"; text: string } | null>(
    null,
  );

  const usable = accounts.data ?? [];
  if (!accounts.loading && usable.length === 0) return null;
  const selected = accountId || usable[0]?.id || "";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const res = await api<{ run: SyncRun; offer: Offer | null }>("/products", {
        method: "POST",
        body: { marketplace_account_id: selected, ref },
      });
      setMsg(
        res.offer
          ? { tone: "success", text: `Produto adicionado: ${res.offer.title}` }
          : {
              tone: "warning",
              text: "O marketplace não retornou este produto (indisponível ou inacessível).",
            },
      );
      setRef("");
      await onImported();
    } catch (err) {
      setMsg({
        tone: "error",
        text: err instanceof ApiError ? err.message : "Falha ao adicionar.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      title="Adicionar produto"
      description="Cole o link oficial do produto (https) ou o código (ASIN / MLB)."
    >
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <div className="w-56">
          <Field label="Conta" htmlFor="imp-acc">
            <Select id="imp-acc" value={selected} onChange={(e) => setAccountId(e.target.value)}>
              {usable.map((a) => (
                <option key={a.id} value={a.id}>
                  {MARKETPLACE_LABELS[a.marketplace]} — {a.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <div className="min-w-72 flex-1">
          <Field label="Link ou código" htmlFor="imp-ref">
            <Input
              id="imp-ref"
              required
              minLength={6}
              maxLength={2000}
              value={ref}
              onChange={(e) => setRef(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" loading={busy}>
          Adicionar
        </Button>
      </form>
      {msg && (
        <div className="mt-3">
          <Alert tone={msg.tone}>{msg.text}</Alert>
        </div>
      )}
    </Section>
  );
}

function PageImportForm({ onImported }: { onImported: () => Promise<void> }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      const res = await api<{ offer: Offer | null }>("/products/from-page", {
        method: "POST",
        body: { url },
      });
      setMsg({ tone: "success", text: `Lido da página: ${res.offer?.title ?? "produto"}` });
      setUrl("");
      await onImported();
    } catch (err) {
      setMsg({
        tone: "error",
        text: err instanceof ApiError ? err.message : "Falha ao ler a página.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      title="Ler produto pela página da loja (sem API)"
      description="Para quando você ainda não tem acesso à API. O preço fica marcado como “lido da página”."
    >
      <div className="mb-3">
        <Alert tone="warning">
          Leitura automática de página pode violar os termos das lojas. O Amazon Associados exige
          preço vindo da API oficial: divulgar preço lido da página com a sua tag pode levar à
          suspensão da conta. A loja também pode bloquear a leitura (captcha).
        </Alert>
      </div>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <div className="min-w-72 flex-1">
          <Field label="Link do produto (amazon.com.br ou mercadolivre.com.br)" htmlFor="page-url">
            <Input
              id="page-url"
              type="url"
              required
              maxLength={2000}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" variant="secondary" loading={busy}>
          Ler página
        </Button>
      </form>
      {msg && (
        <div className="mt-3">
          <Alert tone={msg.tone}>{msg.text}</Alert>
        </div>
      )}
    </Section>
  );
}
