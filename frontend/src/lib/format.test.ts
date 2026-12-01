import { describe, expect, it } from "vitest";

import { assignableRoles, auditLabel, canManage, formatBRL, formatDateTime } from "./format";

describe("regras de papel (espelham o backend)", () => {
  it("owner atribui qualquer papel", () => {
    expect(assignableRoles("owner")).toEqual(["owner", "admin", "operator", "viewer"]);
  });
  it("admin só atribui papéis abaixo dele", () => {
    expect(assignableRoles("admin")).toEqual(["operator", "viewer"]);
  });
  it("viewer não atribui nada", () => {
    expect(assignableRoles("viewer")).toEqual([]);
  });
  it("gerenciar exige hierarquia superior, exceto owner", () => {
    expect(canManage("owner", "owner")).toBe(true);
    expect(canManage("admin", "admin")).toBe(false);
    expect(canManage("admin", "operator")).toBe(true);
    expect(canManage("operator", "viewer")).toBe(true);
  });
});

describe("formatação", () => {
  it("formata BRL", () => {
    expect(formatBRL("29.90").replace(/\s/g, " ")).toBe("R$ 29,90");
  });
  it("formata data no fuso de São Paulo e trata vazio/inválido", () => {
    expect(formatDateTime("2026-11-30T23:00:00Z")).toContain("30/11/2026");
    expect(formatDateTime("2026-11-30T23:00:00Z")).toContain("20:00");
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("lixo")).toBe("—");
  });
  it("traduz ações de auditoria e mantém as desconhecidas", () => {
    expect(auditLabel("member.removed")).toBe("Membro removido");
    expect(auditLabel("x.y")).toBe("x.y");
  });
});
