/**
 * Serviço interno de WhatsApp por QR code do PromoFacil (Baileys).
 *
 * ⚠️ NÃO OFICIAL: automatizar o WhatsApp Web viola os Termos do WhatsApp e o número pode ser
 * banido. O canal só é criado na API com ciência explícita do risco.
 *
 * Escopo deliberadamente restrito:
 * - conecta por QR, lista os grupos da PRÓPRIA conta e ENVIA para grupos;
 * - NÃO assina eventos de mensagens: não lê, não armazena e não "espelha" conversas.
 *
 * Uma sessão por canal (id = UUID do canal no PromoFacil). Sem estado de tenant aqui: a API
 * é quem garante o isolamento. Só aceita chamadas com o token compartilhado e só escuta na
 * rede interna do compose (nenhuma porta publicada).
 *
 * Partes de conexão e cache de grupos adaptadas do pega-oferta (MIT,
 * github.com/matheusmongarde/pega-oferta, servicos/whatsapp).
 */
import http from "node:http";
import crypto from "node:crypto";
import fs from "node:fs/promises";
import fsSync from "node:fs";
import path from "node:path";
import makeWASocket, {
  Browsers,
  DisconnectReason,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  useMultiFileAuthState,
  type WASocket,
} from "@whiskeysockets/baileys";
import pino from "pino";
import QRCode from "qrcode";

const PORT = Number(process.env.PORT) || 4320;
const SESSIONS_DIR = path.resolve(process.env.SESSIONS_DIR || "./sessions");
const TOKEN = (process.env.WHATSAPP_SERVICE_TOKEN || "").trim();
const GROUPS_TTL_MS = 5 * 60_000;
const MAX_BODY = 64 * 1024;
const TEXT_MAX = 4096;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
// Mesmas CDNs aceitas pela API: o Baileys baixa a imagem, então URL arbitrária = SSRF.
const IMAGE_HOSTS = ["media-amazon.com", "ssl-images-amazon.com", "mlstatic.com"];

if (TOKEN.length < 32) {
  console.error("WHATSAPP_SERVICE_TOKEN ausente ou curto demais (mínimo 32 caracteres)");
  process.exit(1);
}

type State = "disconnected" | "waiting_qr" | "connecting" | "connected";

interface Group {
  jid: string;
  name: string;
  participants: number;
  is_admin: boolean;
}

interface Session {
  id: string;
  dir: string;
  sock: WASocket | null;
  state: State;
  qr: string | null;
  number: string | null;
  starting: boolean;
  groups: Group[];
  groupsAt: number;
}

const logger = pino({ level: "silent" });
const sessions = new Map<string, Session>();

function log(event: string, data: Record<string, unknown> = {}) {
  // Logs estruturados sem conteúdo de mensagem nem identificadores de terceiros.
  console.log(JSON.stringify({ ts: new Date().toISOString(), svc: "whatsapp", event, ...data }));
}

function digits(id?: string | null): string {
  return (id || "").split(":")[0]!.split("@")[0]!.replace(/\D/g, "");
}

function session(id: string): Session {
  let s = sessions.get(id);
  if (!s) {
    s = {
      id,
      dir: path.join(SESSIONS_DIR, id),
      sock: null,
      state: "disconnected",
      qr: null,
      number: null,
      starting: false,
      groups: [],
      groupsAt: 0,
    };
    sessions.set(id, s);
  }
  return s;
}

/**
 * Versão do protocolo do WhatsApp Web. A lista embutida/publicada pelo Baileys pode ficar
 * para trás da versão vigente, e o servidor recusa a conexão (código 405). Preferimos a
 * versão atual do WhatsApp Web; a do Baileys é só reserva.
 */
async function currentVersion(): Promise<[number, number, number] | undefined> {
  const web = await fetchLatestWaWebVersion({}).catch(() => null);
  if (web?.isLatest && web.version) return web.version as [number, number, number];
  const lib = await fetchLatestBaileysVersion().catch(() => null);
  return (lib?.version as [number, number, number] | undefined) ?? undefined;
}

async function connect(s: Session): Promise<void> {
  if (s.starting || (s.sock && s.state !== "disconnected")) return;
  s.starting = true;
  try {
    await fs.mkdir(s.dir, { recursive: true });
    const { state, saveCreds } = await useMultiFileAuthState(s.dir);
    const version = await currentVersion();
    const sock = makeWASocket({
      ...(version ? { version } : {}),
      auth: state,
      logger,
      browser: Browsers.macOS("PromoFacil"),
      markOnlineOnConnect: false,
      syncFullHistory: false,
      shouldSyncHistoryMessage: () => false,
    });
    s.sock = sock;
    s.state = "connecting";
    sock.ev.on("creds.update", saveCreds);
    sock.ev.on("connection.update", async (u) => {
      if (s.sock !== sock) return;
      if (u.qr) {
        s.state = "waiting_qr";
        s.qr = await QRCode.toDataURL(u.qr, { margin: 1, width: 320 }).catch(() => null);
      }
      if (u.connection === "open") {
        s.state = "connected";
        s.qr = null;
        s.number = digits(sock.user?.id) || null;
        log("connected", { session: s.id });
        refreshGroups(s, true).catch(() => {});
      }
      if (u.connection === "close") {
        const code = (u.lastDisconnect?.error as { output?: { statusCode?: number } } | undefined)
          ?.output?.statusCode;
        s.sock = null;
        s.state = "disconnected";
        s.qr = null;
        log("closed", { session: s.id, code, reason: (u.lastDisconnect?.error as Error | undefined)?.message?.slice(0, 120) });
        if (code === DisconnectReason.loggedOut || code === DisconnectReason.badSession) {
          await fs.rm(s.dir, { recursive: true, force: true });
          s.number = null;
          s.groups = [];
          return;
        }
        if (fsSync.existsSync(path.join(s.dir, "creds.json"))) {
          setTimeout(() => connect(s).catch(() => {}), 5000);
        }
      }
    });
    // Intencionalmente NÃO há handler de "messages.upsert" / "messaging-history.set".
  } finally {
    s.starting = false;
  }
}

async function refreshGroups(s: Session, force = false): Promise<Group[]> {
  if (!s.sock || s.state !== "connected") return s.groups;
  if (!force && s.groups.length && Date.now() - s.groupsAt < GROUPS_TTL_MS) return s.groups;
  const me = digits(s.sock.user?.id);
  const all = await s.sock.groupFetchAllParticipating();
  s.groups = Object.values(all)
    .map((g) => ({
      jid: g.id,
      name: g.subject || g.id,
      participants: g.participants?.length ?? 0,
      is_admin: (g.participants || []).some(
        (p) =>
          [p.id, (p as { phoneNumber?: string }).phoneNumber].some((x) => digits(x) === me) &&
          (p.admin === "admin" || p.admin === "superadmin"),
      ),
    }))
    .sort((a, b) => Number(b.is_admin) - Number(a.is_admin) || b.participants - a.participants);
  s.groupsAt = Date.now();
  return s.groups;
}

function safeImage(url: unknown): string | null {
  if (typeof url !== "string" || !url) return null;
  try {
    const u = new URL(url);
    const host = u.hostname.toLowerCase();
    if (u.protocol !== "https:" || u.username || (u.port && u.port !== "443")) return null;
    return IMAGE_HOSTS.some((h) => host === h || host.endsWith(`.${h}`)) ? url : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------- HTTP

class HttpError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

function authorized(req: http.IncomingMessage): boolean {
  const h = req.headers.authorization || "";
  const got = h.startsWith("Bearer ") ? h.slice(7) : "";
  const a = crypto.createHash("sha256").update(got).digest();
  const b = crypto.createHash("sha256").update(TOKEN).digest();
  return crypto.timingSafeEqual(a, b);
}

async function readJson(req: http.IncomingMessage): Promise<Record<string, unknown>> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > MAX_BODY) throw new HttpError(413, "payload_too_large", "Corpo grande demais");
    chunks.push(chunk as Buffer);
  }
  if (!chunks.length) return {};
  try {
    const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    throw new HttpError(400, "invalid_json", "JSON inválido");
  }
}

function reply(res: http.ServerResponse, status: number, body: unknown) {
  res.writeHead(status, { "Content-Type": "application/json", "Cache-Control": "no-store" });
  res.end(JSON.stringify(body));
}

async function route(req: http.IncomingMessage, res: http.ServerResponse) {
  const url = new URL(req.url || "/", "http://localhost");
  if (req.method === "GET" && url.pathname === "/health") {
    return reply(res, 200, { status: "ok", sessions: sessions.size });
  }
  if (!authorized(req)) throw new HttpError(401, "unauthorized", "Token inválido");

  const m = url.pathname.match(/^\/sessions\/([^/]+)(\/[a-z]+)?$/);
  if (!m || !UUID.test(m[1]!)) throw new HttpError(404, "not_found", "Rota inexistente");
  const s = session(m[1]!);
  const action = m[2] || "";

  if (req.method === "GET" && action === "") {
    return reply(res, 200, { state: s.state, qr: s.qr, number: s.number });
  }
  if (req.method === "POST" && action === "/connect") {
    await connect(s);
    return reply(res, 200, { state: s.state, qr: s.qr, number: s.number });
  }
  if (req.method === "GET" && action === "/groups") {
    if (s.state !== "connected") throw new HttpError(409, "not_connected", "WhatsApp não conectado");
    return reply(res, 200, await refreshGroups(s, url.searchParams.get("refresh") === "1"));
  }
  if (req.method === "POST" && action === "/send") {
    if (!s.sock || s.state !== "connected") {
      throw new HttpError(409, "not_connected", "WhatsApp não conectado");
    }
    const body = await readJson(req);
    const jid = String(body.jid || "");
    const text = String(body.text || "");
    if (!jid.endsWith("@g.us")) throw new HttpError(422, "invalid_jid", "Só envio para grupos");
    if (!text || text.length > TEXT_MAX) throw new HttpError(422, "invalid_text", "Texto inválido");
    const image = safeImage(body.image_url);
    try {
      const sent = image
        ? await s.sock.sendMessage(jid, { image: { url: image }, caption: text })
        : await s.sock.sendMessage(jid, { text });
      log("sent", { session: s.id, with_image: Boolean(image) });
      return reply(res, 200, { message_id: sent?.key?.id ?? null });
    } catch (err) {
      log("send_failed", { session: s.id, error: (err as Error)?.name });
      throw new HttpError(502, "send_failed", "O WhatsApp recusou o envio");
    }
  }
  if (req.method === "DELETE" && action === "") {
    try {
      await s.sock?.logout();
    } catch {
      /* sessão já caída */
    }
    s.sock = null;
    s.state = "disconnected";
    await fs.rm(s.dir, { recursive: true, force: true });
    sessions.delete(s.id);
    log("logged_out", { session: s.id });
    return reply(res, 200, { state: "disconnected" });
  }
  throw new HttpError(404, "not_found", "Rota inexistente");
}

const server = http.createServer((req, res) => {
  route(req, res).catch((err: unknown) => {
    if (err instanceof HttpError) return reply(res, err.status, { error: err.code, message: err.message });
    log("internal_error", { error: (err as Error)?.name });
    reply(res, 500, { error: "internal_error", message: "Erro interno" });
  });
});

async function main() {
  await fs.mkdir(SESSIONS_DIR, { recursive: true });
  // Reconecta sessões que já tinham sido pareadas.
  for (const entry of await fs.readdir(SESSIONS_DIR, { withFileTypes: true })) {
    if (entry.isDirectory() && UUID.test(entry.name) &&
        fsSync.existsSync(path.join(SESSIONS_DIR, entry.name, "creds.json"))) {
      connect(session(entry.name)).catch(() => {});
    }
  }
  server.listen(PORT, "0.0.0.0", () => log("listening", { port: PORT }));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
