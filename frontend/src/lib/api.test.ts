import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  __setFetch,
  api,
  hasAccessToken,
  refreshSession,
  setAccessToken,
  setSessionExpiredHandler,
} from "./api";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Call = { url: string; init?: RequestInit };

function mockFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  __setFetch(async (input, init) => {
    const url = String(input);
    calls.push({ url, init });
    return handler(url, init);
  });
  return calls;
}

const authHeader = (c: Call) => (c.init?.headers as Record<string, string>)?.Authorization;

beforeEach(() => {
  setAccessToken(null);
  setSessionExpiredHandler(null);
});

afterEach(() => vi.restoreAllMocks());

describe("api()", () => {
  it("envia o bearer token e devolve o JSON", async () => {
    setAccessToken("tok-1");
    const calls = mockFetch(() => json(200, { ok: true }));
    await expect(api("/tenant")).resolves.toEqual({ ok: true });
    expect(calls[0].url).toBe("/api/v1/tenant");
    expect(authHeader(calls[0])).toBe("Bearer tok-1");
    expect(calls[0].init?.credentials).toBe("same-origin");
  });

  it("não envia token em rotas públicas", async () => {
    setAccessToken("tok-1");
    const calls = mockFetch(() => json(200, {}));
    await api("/auth/login", { method: "POST", body: {}, auth: false });
    expect(authHeader(calls[0])).toBeUndefined();
  });

  it("em 401 renova a sessão uma vez e repete a requisição", async () => {
    setAccessToken("expirado");
    const calls = mockFetch((url, init) => {
      if (url.endsWith("/auth/refresh")) return json(200, { access_token: "novo" });
      const auth = (init?.headers as Record<string, string>).Authorization;
      return auth === "Bearer novo" ? json(200, { ok: 1 }) : json(401, { error: "invalid_token" });
    });
    await expect(api("/auth/me")).resolves.toEqual({ ok: 1 });
    expect(calls.map((c) => c.url)).toEqual([
      "/api/v1/auth/me",
      "/api/v1/auth/refresh",
      "/api/v1/auth/me",
    ]);
  });

  it("se o refresh falhar, avisa que a sessão expirou e propaga o 401", async () => {
    setAccessToken("expirado");
    const expired = vi.fn();
    setSessionExpiredHandler(expired);
    mockFetch((url) =>
      url.endsWith("/auth/refresh")
        ? json(401, { error: "invalid_refresh", message: "Sessão inválida" })
        : json(401, { error: "invalid_token", message: "Token inválido" }),
    );
    await expect(api("/auth/me")).rejects.toMatchObject({ status: 401, code: "invalid_token" });
    expect(expired).toHaveBeenCalledOnce();
    expect(hasAccessToken()).toBe(false);
  });

  it("converte erro padrão da API em ApiError com request_id", async () => {
    mockFetch(() =>
      json(409, { error: "already_member", message: "Já é membro", request_id: "r1" }),
    );
    const err = await api("/x").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({
      status: 409,
      code: "already_member",
      message: "Já é membro",
      requestId: "r1",
    });
  });

  it("converte erro de validação do FastAPI (422)", async () => {
    mockFetch(() =>
      json(422, { detail: [{ loc: ["body", "email"], msg: "value is not a valid email" }] }),
    );
    await expect(api("/x", { method: "POST", body: {} })).rejects.toMatchObject({
      code: "validation_error",
      message: "email: value is not a valid email",
    });
  });

  it("trata falha de rede", async () => {
    __setFetch(async () => {
      throw new TypeError("Failed to fetch");
    });
    await expect(api("/x")).rejects.toMatchObject({ code: "network_error", status: 0 });
  });

  it("devolve undefined em 204", async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    await expect(api("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});

describe("refreshSession()", () => {
  it("é single-flight: chamadas simultâneas fazem um único refresh", async () => {
    let resolve!: (r: Response) => void;
    const calls = mockFetch(() => new Promise<Response>((r) => (resolve = r)));
    const p1 = refreshSession();
    const p2 = refreshSession();
    resolve(json(200, { access_token: "x" }));
    await expect(Promise.all([p1, p2])).resolves.toEqual([true, true]);
    expect(calls).toHaveLength(1);
    expect(hasAccessToken()).toBe(true);
  });
});
