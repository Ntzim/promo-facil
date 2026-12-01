"use client";

import { useEffect, useState } from "react";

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
  Table,
  Td,
  Th,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { CHANNEL_LABELS, CHANNEL_STATUS, MARKETPLACE_LABELS } from "@/lib/format";
import type {
  Channel,
  Destination,
  MarketplaceCode,
  WhatsAppGroup,
  WhatsAppStatus,
} from "@/lib/types";
import { useResource } from "@/lib/use-resource";

export default function ChannelsPage() {
  return (
    <RequirePermission permission="publications:read">
      <Channels />
    </RequirePermission>
  );
}

function errMsg(e: unknown) {
  return e instanceof ApiError ? e.message : "Não foi possível concluir a ação.";
}

function Channels() {
  const { can } = useAuth();
  const channels = useResource<Channel[]>("/channels");
  const manage = can("channels:manage");

  if (channels.loading && !channels.data) return <LoadingBlock />;
  if (channels.error) return <Alert>{channels.error}</Alert>;

  return (
    <>
      <PageHeader
        title="Canais"
        description="Onde as ofertas são publicadas: bots do Telegram e números de WhatsApp, com os grupos de destino."
      />

      {!channels.data?.length ? (
        <Section title="Nenhum canal conectado">
          <EmptyState title="Conecte um bot do Telegram ou um número de WhatsApp">
            {manage ? "Use os formulários abaixo." : "Peça a um administrador para conectar."}
          </EmptyState>
        </Section>
      ) : (
        channels.data.map((ch) => (
          <ChannelSection key={ch.id} channel={ch} manage={manage} onChange={channels.reload} />
        ))
      )}

      {manage && (
        <>
          <TelegramForm onCreated={channels.reload} />
          <WhatsAppForm onCreated={channels.reload} />
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- canal

function ChannelSection({
  channel,
  manage,
  onChange,
}: {
  channel: Channel;
  manage: boolean;
  onChange: () => Promise<void>;
}) {
  const st = CHANNEL_STATUS[channel.status];
  return (
    <Section
      title={`${channel.name} · ${CHANNEL_LABELS[channel.type]}`}
      description={channel.external_id ? `Conta: ${channel.external_id}` : undefined}
      actions={
        manage && (
          <ConfirmButton
            title="Remover canal"
            description={
              channel.type === "whatsapp_web"
                ? "O número será desconectado do PromoFacil e a sessão apagada. Os destinos deste canal também saem."
                : "O bot deixa de ser usado e os destinos deste canal saem. O bot continua existindo no Telegram."
            }
            confirmLabel="Remover"
            onConfirm={async () => {
              await api(`/channels/${channel.id}`, { method: "DELETE" });
              await onChange();
            }}
          >
            Remover canal
          </ConfirmButton>
        )
      }
    >
      <div className="mb-3 space-y-2">
        <p className="text-sm">
          <Badge tone={st.tone}>{st.label}</Badge>{" "}
          {channel.status_detail && <span className="text-ink-muted">{channel.status_detail}</span>}
        </p>
        {channel.unofficial && (
          <Alert tone="warning">
            Canal <strong>não oficial</strong>: automação do WhatsApp Web, sujeita a banimento do
            número. Mantenha o ritmo baixo e envie só para grupos seus.
          </Alert>
        )}
      </div>

      {channel.type === "whatsapp_web" && channel.status !== "active" && manage && (
        <WhatsAppPairing channelId={channel.id} onConnected={onChange} />
      )}

      <Destinations channel={channel} manage={manage} onChange={onChange} />
    </Section>
  );
}

function WhatsAppPairing({
  channelId,
  onConnected,
}: {
  channelId: string;
  onConnected: () => Promise<void>;
}) {
  const [status, setStatus] = useState<WhatsAppStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const s = await api<WhatsAppStatus>(`/channels/${channelId}/whatsapp`);
        if (!alive) return;
        setStatus(s);
        setError(null);
        if (s.state === "connected") await onConnected();
      } catch (e) {
        if (alive) setError(errMsg(e));
      }
    };
    void tick();
    const id = setInterval(tick, 3000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [channelId, onConnected]);

  async function newQr() {
    setBusy(true);
    try {
      setStatus(
        await api<WhatsAppStatus>(`/channels/${channelId}/whatsapp/connect`, { method: "POST" }),
      );
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mb-4 rounded-md border border-line bg-surface p-4">
      {error && <Alert>{error}</Alert>}
      {status?.qr ? (
        <div className="flex flex-wrap items-center gap-6">
          {/* eslint-disable-next-line @next/next/no-img-element -- data URL gerada pelo serviço */}
          <img src={status.qr} alt="QR code para conectar o WhatsApp" width={240} height={240} />
          <ol className="list-inside list-decimal space-y-1 text-sm text-ink-muted">
            <li>Abra o WhatsApp no celular do número que vai enviar.</li>
            <li>Toque em Configurações → Aparelhos conectados → Conectar aparelho.</li>
            <li>Aponte a câmera para este QR. Ele se renova sozinho.</li>
          </ol>
        </div>
      ) : (
        <div className="flex items-center gap-3 text-sm text-ink-muted">
          {status?.state === "disconnected" ? "Sessão desconectada." : "Preparando o QR code…"}
          <Button size="sm" variant="secondary" loading={busy} onClick={newQr}>
            Gerar novo QR
          </Button>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- destinos

function Destinations({
  channel,
  manage,
  onChange,
}: {
  channel: Channel;
  manage: boolean;
  onChange: () => Promise<void>;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  return (
    <>
      {channel.destinations.length === 0 ? (
        <EmptyState title="Nenhum destino">
          {channel.type === "telegram"
            ? "Adicione o @ do canal ou o ID do grupo onde o bot é membro."
            : "Conecte o número e escolha os grupos."}
        </EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <Th>Destino</Th>
              <Th>Envio automático</Th>
              <Th>Regras</Th>
              <Th className="text-right">Ações</Th>
            </tr>
          </thead>
          <tbody>
            {channel.destinations.map((d) => (
              <tr key={d.id}>
                <Td>
                  <p className="font-medium">
                    {d.name} {!d.active && <Badge>Pausado</Badge>}
                  </p>
                  <p className="font-mono text-xs text-ink-muted">{d.external_id}</p>
                </Td>
                <Td>
                  {d.auto_enabled ? <Badge tone="ok">Ligado</Badge> : <Badge>Desligado</Badge>}
                </Td>
                <Td className="text-xs text-ink-muted">{rulesSummary(d)}</Td>
                <Td className="text-right">
                  {manage && (
                    <div className="flex justify-end gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setEditing(editing === d.id ? null : d.id)}
                      >
                        {editing === d.id ? "Fechar" : "Configurar"}
                      </Button>
                      <ConfirmButton
                        title="Remover destino"
                        description={`"${d.name}" deixa de receber ofertas. O histórico de publicações continua.`}
                        confirmLabel="Remover"
                        onConfirm={async () => {
                          await api(`/destinations/${d.id}`, { method: "DELETE" });
                          await onChange();
                        }}
                      >
                        Remover
                      </ConfirmButton>
                    </div>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {editing && (
        <DestinationRules
          key={editing}
          dest={channel.destinations.find((d) => d.id === editing)!}
          onSaved={async () => {
            setEditing(null);
            await onChange();
          }}
        />
      )}
      {manage && channel.status === "active" && (
        <AddDestination channel={channel} onAdded={onChange} />
      )}
    </>
  );
}

function rulesSummary(d: Destination): string {
  const parts = [];
  if (d.min_discount_pct) parts.push(`desconto ≥ ${Number(d.min_discount_pct).toFixed(0)}%`);
  if (d.max_price) parts.push(`até R$ ${Number(d.max_price).toFixed(2).replace(".", ",")}`);
  if (d.marketplaces?.length)
    parts.push(d.marketplaces.map((m) => MARKETPLACE_LABELS[m]).join("/"));
  if (d.keywords?.length) parts.push(`termos: ${d.keywords.join(", ")}`);
  parts.push(`${d.posts_per_run} por rodada`);
  return parts.join(" · ");
}

function DestinationRules({ dest, onSaved }: { dest: Destination; onSaved: () => Promise<void> }) {
  const [form, setForm] = useState({
    active: dest.active,
    auto_enabled: dest.auto_enabled,
    min_discount_pct: dest.min_discount_pct ?? "",
    max_price: dest.max_price ?? "",
    marketplaces: dest.marketplaces ?? [],
    keywords: (dest.keywords ?? []).join(", "),
    posts_per_run: String(dest.posts_per_run),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/destinations/${dest.id}`, {
        method: "PATCH",
        body: {
          active: form.active,
          auto_enabled: form.auto_enabled,
          min_discount_pct: form.min_discount_pct === "" ? null : form.min_discount_pct,
          max_price: form.max_price === "" ? null : form.max_price,
          marketplaces: form.marketplaces.length ? form.marketplaces : null,
          keywords: form.keywords.trim()
            ? form.keywords
                .split(",")
                .map((k) => k.trim())
                .filter(Boolean)
            : null,
          posts_per_run: Number(form.posts_per_run),
        },
      });
      await onSaved();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  function toggleMk(m: MarketplaceCode) {
    setForm((f) => ({
      ...f,
      marketplaces: f.marketplaces.includes(m)
        ? f.marketplaces.filter((x) => x !== m)
        : [...f.marketplaces, m],
    }));
  }

  return (
    <form onSubmit={save} className="mt-3 space-y-4 rounded-md border border-line bg-surface p-4">
      <p className="text-sm font-medium">Regras de “{dest.name}”</p>
      {error && <Alert>{error}</Alert>}
      <div className="flex flex-wrap gap-6 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={form.active}
            onChange={(e) => setForm({ ...form, active: e.target.checked })}
          />
          Destino ativo
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={form.auto_enabled}
            onChange={(e) => setForm({ ...form, auto_enabled: e.target.checked })}
          />
          Envio automático (piloto)
        </label>
      </div>
      <div className="grid gap-4 sm:grid-cols-4">
        <Field label="Desconto mínimo (%)" htmlFor="r-disc" hint="Vazio = qualquer">
          <Input
            id="r-disc"
            type="number"
            min={0}
            max={99}
            value={form.min_discount_pct}
            onChange={(e) => setForm({ ...form, min_discount_pct: e.target.value })}
          />
        </Field>
        <Field label="Preço máximo (R$)" htmlFor="r-price" hint="Vazio = qualquer">
          <Input
            id="r-price"
            type="number"
            min={1}
            step="0.01"
            value={form.max_price}
            onChange={(e) => setForm({ ...form, max_price: e.target.value })}
          />
        </Field>
        <Field label="Ofertas por rodada" htmlFor="r-ppr">
          <Input
            id="r-ppr"
            type="number"
            min={1}
            max={10}
            value={form.posts_per_run}
            onChange={(e) => setForm({ ...form, posts_per_run: e.target.value })}
          />
        </Field>
        <Field label="Termos no título" htmlFor="r-kw" hint="Separe por vírgula">
          <Input
            id="r-kw"
            value={form.keywords}
            placeholder="air fryer, fone"
            onChange={(e) => setForm({ ...form, keywords: e.target.value })}
          />
        </Field>
      </div>
      <div className="flex gap-4 text-sm">
        <span className="text-ink-muted">Lojas:</span>
        {(["amazon", "mercadolivre"] as MarketplaceCode[]).map((m) => (
          <label key={m} className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.marketplaces.includes(m)}
              onChange={() => toggleMk(m)}
            />
            {MARKETPLACE_LABELS[m]}
          </label>
        ))}
        <span className="text-xs text-ink-faint">(nenhuma marcada = todas)</span>
      </div>
      <Button type="submit" loading={busy}>
        Salvar regras
      </Button>
    </form>
  );
}

function AddDestination({ channel, onAdded }: { channel: Channel; onAdded: () => Promise<void> }) {
  const [value, setValue] = useState("");
  const [groups, setGroups] = useState<WhatsAppGroup[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const existing = new Set(channel.destinations.map((d) => d.external_id));

  async function add(externalId: string, name?: string) {
    setBusy(true);
    setError(null);
    try {
      await api(`/channels/${channel.id}/destinations`, {
        method: "POST",
        body: { external_id: externalId, name },
      });
      setValue("");
      await onAdded();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  async function loadGroups(refresh = false) {
    setBusy(true);
    setError(null);
    try {
      setGroups(
        await api<WhatsAppGroup[]>(`/channels/${channel.id}/whatsapp/groups?refresh=${refresh}`),
      );
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  if (channel.type === "telegram") {
    return (
      <form
        className="mt-3 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void add(value.trim());
        }}
      >
        <div className="min-w-64">
          <Field
            label="Novo destino"
            htmlFor={`tg-${channel.id}`}
            hint="@canal ou ID do grupo (ex.: -1001234567890)"
          >
            <Input
              id={`tg-${channel.id}`}
              required
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" variant="secondary" loading={busy}>
          Adicionar
        </Button>
        {error && <Alert>{error}</Alert>}
      </form>
    );
  }

  return (
    <div className="mt-3 space-y-3">
      {error && <Alert>{error}</Alert>}
      {!groups ? (
        <Button variant="secondary" loading={busy} onClick={() => loadGroups(false)}>
          Escolher grupos do WhatsApp
        </Button>
      ) : (
        <>
          <div className="flex items-center justify-between">
            <p className="text-sm font-medium">Grupos deste número</p>
            <Button size="sm" variant="ghost" loading={busy} onClick={() => loadGroups(true)}>
              Atualizar lista
            </Button>
          </div>
          <Table>
            <thead>
              <tr>
                <Th>Grupo</Th>
                <Th>Participantes</Th>
                <Th className="text-right">Ação</Th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.jid}>
                  <Td>
                    {g.name} {g.is_admin && <Badge tone="ok">Admin</Badge>}
                  </Td>
                  <Td className="tabular-nums">{g.participants}</Td>
                  <Td className="text-right">
                    {existing.has(g.jid) ? (
                      <span className="text-xs text-ink-muted">Já é destino</span>
                    ) : (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy}
                        onClick={() => add(g.jid, g.name)}
                      >
                        Usar este grupo
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- novos canais

function TelegramForm({ onCreated }: { onCreated: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/channels/telegram", { method: "POST", body: { name, bot_token: token.trim() } });
      setName("");
      setToken("");
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section
      title="Conectar bot do Telegram (oficial)"
      description="Crie um bot com o @BotFather, adicione-o ao seu canal/grupo (em canais, como administrador) e cole o token aqui."
    >
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        {error && <Alert>{error}</Alert>}
        <div className="w-56">
          <Field label="Nome do canal" htmlFor="tg-name">
            <Input
              id="tg-name"
              required
              minLength={2}
              maxLength={60}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
        </div>
        <div className="min-w-72 flex-1">
          <Field label="Token do bot" htmlFor="tg-token">
            <Input
              id="tg-token"
              type="password"
              autoComplete="off"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" loading={busy}>
          Conectar
        </Button>
      </form>
    </Section>
  );
}

function WhatsAppForm({ onCreated }: { onCreated: () => Promise<void> }) {
  const terms = useResource<{ text: string }>("/channels/whatsapp/risk-terms");
  const [name, setName] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!terms.data) return;
    setBusy(true);
    setError(null);
    try {
      await api("/channels/whatsapp", {
        method: "POST",
        body: { name, risk_acknowledgement: terms.data.text },
      });
      setName("");
      setAccepted(false);
      await onCreated();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Conectar WhatsApp por QR code (não oficial)">
      <form onSubmit={submit} className="space-y-3">
        <Alert tone="warning">
          {terms.data?.text ?? "Carregando termo de risco…"} A alternativa oficial é a WhatsApp
          Business Platform (Cloud API).
        </Alert>
        {error && <Alert>{error}</Alert>}
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            checked={accepted}
            onChange={(e) => setAccepted(e.target.checked)}
          />
          Li e aceito o risco descrito acima.
        </label>
        <div className="flex flex-wrap items-end gap-3">
          <div className="w-56">
            <Field label="Nome do canal" htmlFor="wa-name">
              <Input
                id="wa-name"
                required
                minLength={2}
                maxLength={60}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </Field>
          </div>
          <Button type="submit" loading={busy} disabled={!accepted || !terms.data}>
            Gerar QR code
          </Button>
        </div>
      </form>
    </Section>
  );
}
