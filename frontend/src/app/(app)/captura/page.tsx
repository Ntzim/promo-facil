"use client";

import Link from "next/link";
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
  MARKETPLACE_LABELS,
  RUN_KIND,
  RUN_STATUS,
  formatDateTime,
  formatInterval,
} from "@/lib/format";
import type { DiscoverySearch, MarketplaceAccount, SyncRun } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function CapturePage() {
  return (
    <RequirePermission permission="products:read">
      <Capture />
    </RequirePermission>
  );
}

function errMsg(e: unknown) {
  return e instanceof ApiError ? e.message : "Não foi possível concluir a ação.";
}

function Capture() {
  const { can } = useAuth();
  const accounts = useResource<MarketplaceAccount[]>("/marketplace-accounts");
  const searches = useResource<DiscoverySearch[]>("/discovery/searches");
  const runs = useResource<SyncRun[]>("/sync-runs?limit=30");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{
    tone: "success" | "error" | "warning";
    text: string;
  } | null>(null);
  const accountById = new Map(accounts.data?.map((a) => [a.id, a]) ?? []);

  async function runNow(s: DiscoverySearch) {
    setBusy(s.id);
    setNotice(null);
    try {
      const run = await api<SyncRun>("/products/sync", {
        method: "POST",
        body: { search_id: s.id },
      });
      const st = RUN_STATUS[run.status];
      setNotice({
        tone:
          run.status === "succeeded" ? "success" : run.status === "failed" ? "error" : "warning",
        text:
          run.status === "succeeded"
            ? `"${s.name}": ${run.items_found} encontrado(s), ${run.items_new} novo(s).`
            : `"${s.name}": ${st.label}. ${run.error_detail ?? ""}`,
      });
      await Promise.all([searches.reload(), runs.reload()]);
    } catch (e) {
      setNotice({ tone: "error", text: errMsg(e) });
    } finally {
      setBusy(null);
    }
  }

  async function toggle(s: DiscoverySearch) {
    setBusy(s.id);
    try {
      await api(`/discovery/searches/${s.id}`, { method: "PATCH", body: { active: !s.active } });
      await searches.reload();
    } catch (e) {
      setNotice({ tone: "error", text: errMsg(e) });
    } finally {
      setBusy(null);
    }
  }

  if (accounts.loading && !accounts.data) return <LoadingBlock />;

  return (
    <>
      <PageHeader
        title="Captura"
        description="Buscas que encontram produtos automaticamente nos marketplaces conectados (WF-01)."
      />

      {!accounts.data?.length ? (
        <EmptyState title="Nenhuma conta de marketplace">
          Conecte uma conta em{" "}
          <Link href="/marketplaces" className="underline">
            Marketplaces
          </Link>{" "}
          para criar buscas.
        </EmptyState>
      ) : (
        can("products:write") && <SearchForm accounts={accounts.data} onCreated={searches.reload} />
      )}

      <Section title="Buscas">
        {notice && (
          <div className="mb-3">
            <Alert tone={notice.tone}>{notice.text}</Alert>
          </div>
        )}
        {searches.loading && !searches.data ? (
          <LoadingBlock />
        ) : searches.error ? (
          <Alert>{searches.error}</Alert>
        ) : !searches.data?.length ? (
          <EmptyState title="Nenhuma busca criada" />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Busca</Th>
                <Th>Conta</Th>
                <Th>Frequência</Th>
                <Th>Próxima execução</Th>
                <Th className="text-right">Ações</Th>
              </tr>
            </thead>
            <tbody>
              {searches.data.map((s) => {
                const acc = accountById.get(s.marketplace_account_id);
                return (
                  <tr key={s.id}>
                    <Td>
                      <p className="font-medium">
                        {s.name} {!s.active && <Badge>Pausada</Badge>}
                      </p>
                      <p className="text-xs text-ink-muted">
                        {[
                          s.keywords && `"${s.keywords}"`,
                          s.category_id && `categoria ${s.category_id}`,
                        ]
                          .filter(Boolean)
                          .join(" · ")}{" "}
                        · até {s.max_results} itens
                      </p>
                    </Td>
                    <Td>{acc ? `${MARKETPLACE_LABELS[acc.marketplace]} — ${acc.label}` : "—"}</Td>
                    <Td>a cada {formatInterval(s.interval_minutes)}</Td>
                    <Td className="text-ink-muted">
                      {s.active ? formatDateTime(s.next_run_at) : "—"}
                    </Td>
                    <Td className="text-right">
                      <div className="flex justify-end gap-2">
                        {can("discovery:run") && (
                          <Button
                            size="sm"
                            variant="secondary"
                            loading={busy === s.id}
                            onClick={() => runNow(s)}
                          >
                            Executar agora
                          </Button>
                        )}
                        {can("products:write") && (
                          <>
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={busy === s.id}
                              onClick={() => toggle(s)}
                            >
                              {s.active ? "Pausar" : "Reativar"}
                            </Button>
                            <ConfirmButton
                              title="Excluir busca"
                              description={`A busca "${s.name}" deixará de rodar. Os produtos já capturados permanecem.`}
                              confirmLabel="Excluir"
                              onConfirm={async () => {
                                await api(`/discovery/searches/${s.id}`, { method: "DELETE" });
                                await searches.reload();
                              }}
                            >
                              Excluir
                            </ConfirmButton>
                          </>
                        )}
                      </div>
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Section>

      <Section
        title="Execuções recentes"
        description="Captura, atualização de preços e importações. Falhas mostram o motivo."
        actions={
          <Button size="sm" variant="secondary" onClick={runs.reload} loading={runs.loading}>
            Atualizar
          </Button>
        }
      >
        {runs.error ? (
          <Alert>{runs.error}</Alert>
        ) : !runs.data?.length ? (
          <EmptyState title="Nenhuma execução ainda" />
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Início</Th>
                <Th>Tipo</Th>
                <Th>Status</Th>
                <Th className="text-right">Encontrados / novos</Th>
                <Th>Detalhe</Th>
              </tr>
            </thead>
            <tbody>
              {runs.data.map((r) => {
                const st = RUN_STATUS[r.status];
                return (
                  <tr key={r.id}>
                    <Td className="whitespace-nowrap text-ink-muted">
                      {formatDateTime(r.started_at)}
                    </Td>
                    <Td>
                      {RUN_KIND[r.kind]}
                      <p className="text-xs text-ink-muted">
                        {r.trigger === "schedule" ? "Agendada" : "Manual"}
                      </p>
                    </Td>
                    <Td>
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </Td>
                    <Td className="text-right tabular-nums">
                      {r.items_found} / {r.items_new}
                    </Td>
                    <Td className="max-w-xs text-xs text-ink-muted">
                      {r.error_code
                        ? `${r.error_code}${r.error_detail ? `: ${r.error_detail}` : ""}`
                        : "—"}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Section>
    </>
  );
}

function SearchForm({
  accounts,
  onCreated,
}: {
  accounts: MarketplaceAccount[];
  onCreated: () => Promise<void>;
}) {
  const [form, setForm] = useState({
    marketplace_account_id: accounts[0].id,
    name: "",
    keywords: "",
    category_id: "",
    max_results: "20",
    interval_minutes: "360",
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
      await api("/discovery/searches", {
        method: "POST",
        body: {
          marketplace_account_id: form.marketplace_account_id,
          name: form.name,
          keywords: form.keywords.trim() || null,
          category_id: form.category_id.trim() || null,
          max_results: Number(form.max_results),
          interval_minutes: Number(form.interval_minutes),
        },
      });
      setForm((f) => ({ ...f, name: "", keywords: "", category_id: "" }));
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Nova busca">
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Conta" htmlFor="s-acc">
            <Select
              id="s-acc"
              value={form.marketplace_account_id}
              onChange={set("marketplace_account_id")}
            >
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {MARKETPLACE_LABELS[a.marketplace]} — {a.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Nome" htmlFor="s-name">
            <Input
              id="s-name"
              required
              minLength={2}
              maxLength={80}
              value={form.name}
              onChange={set("name")}
            />
          </Field>
          <Field label="Palavras-chave" htmlFor="s-kw" hint="Obrigatório na Amazon.">
            <Input id="s-kw" maxLength={200} value={form.keywords} onChange={set("keywords")} />
          </Field>
          <Field
            label="Categoria (opcional)"
            htmlFor="s-cat"
            hint="ID da categoria no marketplace."
          >
            <Input
              id="s-cat"
              maxLength={40}
              pattern="[A-Za-z0-9_\-]{1,40}"
              value={form.category_id}
              onChange={set("category_id")}
            />
          </Field>
          <Field label="Máximo de itens por execução" htmlFor="s-max">
            <Input
              id="s-max"
              type="number"
              min={1}
              max={50}
              value={form.max_results}
              onChange={set("max_results")}
            />
          </Field>
          <Field label="Frequência" htmlFor="s-int">
            <Select id="s-int" value={form.interval_minutes} onChange={set("interval_minutes")}>
              <option value="60">A cada 1 h</option>
              <option value="180">A cada 3 h</option>
              <option value="360">A cada 6 h</option>
              <option value="720">A cada 12 h</option>
              <option value="1440">Uma vez por dia</option>
            </Select>
          </Field>
        </div>
        <Button type="submit" loading={busy}>
          Criar busca
        </Button>
      </form>
    </Section>
  );
}
