"use client";

import { useState } from "react";

import { RequirePermission } from "@/components/app-shell";
import {
  Alert,
  Button,
  ConfirmButton,
  Field,
  Input,
  LoadingBlock,
  PageHeader,
  Section,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DispatchSettings } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const VARIABLES: [string, string][] = [
  ["{titulo}", "Título do produto"],
  ["{preco}", "Preço atual verificado"],
  ["{preco_de}", "Preço de referência (só com desconto validado)"],
  ["{desconto}", "Desconto validado, ex.: 20%"],
  ["{menor_preco_30d}", "Menor preço em 30 dias (se menor que o atual)"],
  ["{loja}", "Amazon / Mercado Livre"],
  ["{link}", "Link oficial com a sua tag"],
  ["{verificado_em}", "Data/hora da verificação do preço"],
];

export default function DispatchSettingsPage() {
  return (
    <RequirePermission permission="publications:read">
      <SettingsLoader />
    </RequirePermission>
  );
}

function SettingsLoader() {
  const s = useResource<DispatchSettings>("/dispatch-settings");
  if (s.loading && !s.data) return <LoadingBlock />;
  if (s.error) return <Alert>{s.error}</Alert>;
  if (!s.data) return null;
  return <SettingsForm key={JSON.stringify(s.data)} initial={s.data} onSaved={s.reload} />;
}

function SettingsForm({
  initial,
  onSaved,
}: {
  initial: DispatchSettings;
  onSaved: () => Promise<void>;
}) {
  const { can } = useAuth();
  const manage = can("channels:manage");
  const [form, setForm] = useState({
    ...initial,
    window_start: initial.window_start.slice(0, 5),
    window_end: initial.window_end.slice(0, 5),
  });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  async function save(next = form) {
    setBusy(true);
    setMsg(null);
    try {
      await api("/dispatch-settings", {
        method: "PUT",
        body: {
          ...next,
          window_start: `${next.window_start}:00`,
          window_end: `${next.window_end}:00`,
          daily_limit: Number(next.daily_limit),
          min_interval_seconds: Number(next.min_interval_seconds),
          repeat_after_days: Number(next.repeat_after_days),
        },
      });
      setMsg({ tone: "success", text: "Configurações salvas." });
      await onSaved();
    } catch (err) {
      setMsg({ tone: "error", text: err instanceof ApiError ? err.message : "Falha ao salvar." });
    } finally {
      setBusy(false);
    }
  }

  const set =
    (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
      setForm((f) => ({ ...f, [k]: e.target.value }));

  return (
    <>
      <PageHeader
        title="Envio"
        description="Travas, modo teste e modelo da mensagem usados em todos os canais."
      />
      {msg && (
        <div className="mb-4">
          <Alert tone={msg.tone}>{msg.text}</Alert>
        </div>
      )}

      <Section title="Modo teste">
        {initial.test_mode ? (
          <div className="space-y-3">
            <Alert tone="info">
              <strong>Ligado.</strong> Tudo passa pelas mesmas conferências e travas, mas nada é
              enviado de verdade: as publicações ficam registradas como “simuladas”.
            </Alert>
            {manage && (
              <ConfirmButton
                title="Desligar o modo teste"
                description="A partir de agora as ofertas serão enviadas de verdade aos destinos (manualmente e pelo piloto automático, se ligado)."
                confirmLabel="Desligar e enviar de verdade"
                onConfirm={() => save({ ...form, test_mode: false })}
              >
                Desligar modo teste
              </ConfirmButton>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <Alert tone="warning">
              <strong>Desligado:</strong> os envios são reais.
            </Alert>
            {manage && (
              <Button
                variant="secondary"
                loading={busy}
                onClick={() => save({ ...form, test_mode: true })}
              >
                Ligar modo teste
              </Button>
            )}
          </div>
        )}
      </Section>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Section
          title="Travas por canal"
          description="Valem para cada bot/número. O envio manual pode passar por cima delas; a conferência da oferta (preço, estoque, tag), nunca."
        >
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Início da janela" htmlFor="w-start">
              <Input
                id="w-start"
                type="time"
                required
                disabled={!manage}
                value={form.window_start}
                onChange={set("window_start")}
              />
            </Field>
            <Field
              label="Fim da janela"
              htmlFor="w-end"
              hint="Pode virar a meia-noite (ex.: 18:00–02:00)"
            >
              <Input
                id="w-end"
                type="time"
                required
                disabled={!manage}
                value={form.window_end}
                onChange={set("window_end")}
              />
            </Field>
            <Field label="Fuso" htmlFor="tz">
              <Input id="tz" disabled value={form.timezone} readOnly />
            </Field>
            <Field label="Limite por dia (por canal)" htmlFor="dl">
              <Input
                id="dl"
                type="number"
                min={1}
                max={1000}
                disabled={!manage}
                value={form.daily_limit}
                onChange={set("daily_limit")}
              />
            </Field>
            <Field
              label="Intervalo mínimo (segundos)"
              htmlFor="iv"
              hint="Entre dois envios do mesmo canal"
            >
              <Input
                id="iv"
                type="number"
                min={0}
                max={86400}
                disabled={!manage}
                value={form.min_interval_seconds}
                onChange={set("min_interval_seconds")}
              />
            </Field>
            <Field label="Não repetir a mesma oferta por (dias)" htmlFor="rp">
              <Input
                id="rp"
                type="number"
                min={1}
                max={90}
                disabled={!manage}
                value={form.repeat_after_days}
                onChange={set("repeat_after_days")}
              />
            </Field>
          </div>
        </Section>

        <Section
          title="Modelo da mensagem"
          description="Linhas com variável vazia são removidas: sem desconto validado, a linha do desconto não aparece."
        >
          <textarea
            className="block min-h-56 w-full rounded-md border border-line bg-surface p-3 font-mono text-sm focus:border-brand-600 focus:outline-none"
            maxLength={2000}
            disabled={!manage}
            value={form.message_template}
            onChange={set("message_template")}
          />
          <ul className="mt-3 grid gap-1 text-xs text-ink-muted sm:grid-cols-2">
            {VARIABLES.map(([v, d]) => (
              <li key={v}>
                <code className="text-ink">{v}</code> — {d}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-ink-muted">
            Formatação: *negrito*, _itálico_, ~riscado~ (convertida para o Telegram).
          </p>
        </Section>
        {manage && (
          <Button type="submit" loading={busy}>
            Salvar configurações
          </Button>
        )}
      </form>
    </>
  );
}
