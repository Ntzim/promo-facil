/**
 * Cliente HTTP da API PromoFacil.
 *
 * - O access token fica só em memória (nunca em localStorage), protegido contra XSS persistente.
 * - O refresh token vive num cookie HttpOnly que o JavaScript não lê.
 * - Em 401, tenta UM refresh (single-flight: chamadas simultâneas compartilham a mesma
 *   renovação, evitando que a rotação dispare a detecção de reuso) e repete a requisição.
 */

export const API_BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly requestId?: string | null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type FetchLike = typeof fetch;

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onSessionExpired: (() => void) | null = null;
let fetchImpl: FetchLike = (...args) => fetch(...args);

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function hasAccessToken(): boolean {
  return accessToken !== null;
}

export function setSessionExpiredHandler(handler: (() => void) | null): void {
  onSessionExpired = handler;
}

/** Só para testes. */
export function __setFetch(impl: FetchLike): void {
  fetchImpl = impl;
}

export function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      try {
        const res = await fetchImpl(`${API_BASE}/auth/refresh`, {
          method: "POST",
          credentials: "same-origin",
        });
        if (!res.ok) {
          accessToken = null;
          return false;
        }
        const data = (await res.json()) as { access_token: string };
        accessToken = data.access_token;
        return true;
      } catch {
        accessToken = null;
        return false;
      } finally {
        refreshing = null;
      }
    })();
  }
  return refreshing;
}

type ValidationDetail = { msg?: string; loc?: (string | number)[] };

async function toApiError(res: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* corpo vazio ou não-JSON */
  }
  if (body && typeof body === "object") {
    const b = body as { error?: string; message?: string; request_id?: string; detail?: unknown };
    if (b.error) {
      return new ApiError(res.status, b.error, b.message ?? "Erro inesperado", b.request_id);
    }
    if (Array.isArray(b.detail)) {
      // Erro de validação do FastAPI (422).
      const first = b.detail[0] as ValidationDetail | undefined;
      const field = first?.loc?.slice(-1)[0];
      const msg = first?.msg ?? "Dados inválidos";
      return new ApiError(res.status, "validation_error", field ? `${field}: ${msg}` : msg);
    }
  }
  if (res.status >= 500) {
    return new ApiError(
      res.status,
      "server_error",
      "O servidor encontrou um erro. Tente novamente.",
    );
  }
  return new ApiError(res.status, "http_error", `Falha na requisição (${res.status})`);
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  /** false para rotas públicas (login, aceite de convite). */
  auth?: boolean;
};

export async function api<T>(path: string, opts: RequestOptions = {}, retry = true): Promise<T> {
  const { method = "GET", body, auth = true } = opts;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth && accessToken) headers.Authorization = `Bearer ${accessToken}`;

  let res: Response;
  try {
    res = await fetchImpl(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "network_error", "Sem conexão com o servidor. Verifique sua rede.");
  }

  if (res.status === 401 && auth && retry) {
    if (await refreshSession()) return api<T>(path, opts, false);
    onSessionExpired?.();
  }
  if (!res.ok) throw await toApiError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}
