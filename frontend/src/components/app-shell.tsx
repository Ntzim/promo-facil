"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { Button, LoadingBlock, cx } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { ROLE_LABELS } from "@/lib/format";

type NavItem = { href: string; label: string; permission?: string };

// Só entram aqui telas que funcionam. Módulos futuros (Produtos, Ofertas, Canais…)
// aparecem quando forem entregues, nunca como botões sem função.
const NAV: { title?: string; items: NavItem[] }[] = [
  { items: [{ href: "/", label: "Visão geral" }] },
  {
    title: "Operação",
    items: [
      { href: "/produtos", label: "Produtos", permission: "products:read" },
      { href: "/captura", label: "Captura", permission: "products:read" },
      { href: "/publicacoes", label: "Publicações", permission: "publications:read" },
    ],
  },
  {
    title: "Integrações",
    items: [
      { href: "/marketplaces", label: "Marketplaces", permission: "products:read" },
      { href: "/canais", label: "Canais", permission: "publications:read" },
    ],
  },
  {
    title: "Configurações",
    items: [
      { href: "/configuracoes", label: "Organização", permission: "tenant:read" },
      { href: "/configuracoes/envio", label: "Envio", permission: "publications:read" },
      { href: "/configuracoes/equipe", label: "Equipe", permission: "members:read" },
      {
        href: "/configuracoes/tokens",
        label: "Tokens de API",
        permission: "service_tokens:manage",
      },
      { href: "/configuracoes/auditoria", label: "Auditoria", permission: "audit:read" },
    ],
  },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { status, me, can, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (status === "anonymous") router.replace("/login");
  }, [status, router]);

  if (status !== "authenticated" || !me) {
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <LoadingBlock label="Verificando sessão…" />
      </div>
    );
  }

  // Item ativo = o de caminho mais longo que é prefixo da URL (ex.: /produtos/123 -> Produtos).
  const activeHref = NAV.flatMap((g) => g.items.map((i) => i.href))
    .filter((h) => pathname === h || (h !== "/" && pathname.startsWith(`${h}/`)))
    .sort((x, y) => y.length - x.length)[0];

  const nav = (
    <nav aria-label="Navegação principal" className="flex-1 space-y-6 px-3 py-4">
      {NAV.map((group, i) => {
        const items = group.items.filter((it) => !it.permission || can(it.permission));
        if (!items.length) return null;
        return (
          <div key={group.title ?? i}>
            {group.title && (
              <p className="mb-1 px-2 text-xs font-medium uppercase tracking-wide text-ink-faint">
                {group.title}
              </p>
            )}
            <ul className="space-y-0.5">
              {items.map((it) => {
                const active = it.href === activeHref;
                return (
                  <li key={it.href}>
                    <Link
                      href={it.href}
                      aria-current={active ? "page" : undefined}
                      onClick={() => setMenuOpen(false)}
                      className={cx(
                        "block rounded-md px-2 py-1.5 text-sm",
                        active
                          ? "bg-brand-50 font-medium text-brand-700"
                          : "text-ink-muted hover:bg-subtle hover:text-ink",
                      )}
                    >
                      {it.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-dvh">
      <aside
        className={cx(
          "fixed inset-y-0 left-0 z-30 flex w-60 flex-col border-r border-line bg-surface transition-transform md:static md:translate-x-0",
          menuOpen ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <div className="flex h-14 items-center border-b border-line px-5">
          <span className="text-base font-semibold text-ink">PromoFacil</span>
        </div>
        <div className="border-b border-line px-5 py-3">
          <p className="truncate text-sm font-medium text-ink" title={me.tenant.name}>
            {me.tenant.name}
          </p>
          <p className="text-xs text-ink-muted">{ROLE_LABELS[me.role]}</p>
        </div>
        {nav}
        <div className="border-t border-line px-5 py-3">
          <p className="truncate text-sm text-ink" title={me.email}>
            {me.full_name}
          </p>
          <p className="mb-2 truncate text-xs text-ink-muted">{me.email}</p>
          <Button
            variant="secondary"
            size="sm"
            className="w-full"
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
          >
            Sair
          </Button>
        </div>
      </aside>

      {menuOpen && (
        <button
          type="button"
          aria-label="Fechar menu"
          className="fixed inset-0 z-20 bg-black/20 md:hidden"
          onClick={() => setMenuOpen(false)}
        />
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center border-b border-line bg-surface px-4 md:hidden">
          <Button
            variant="ghost"
            size="sm"
            aria-label="Abrir menu"
            onClick={() => setMenuOpen(true)}
          >
            ☰
          </Button>
          <span className="ml-2 font-semibold">PromoFacil</span>
        </header>
        <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 md:px-8">{children}</main>
      </div>
    </div>
  );
}

/** Mostra o conteúdo só se o usuário tiver a permissão (a API também valida). */
export function RequirePermission({
  permission,
  children,
}: {
  permission: string;
  children: React.ReactNode;
}) {
  const { can } = useAuth();
  if (!can(permission)) {
    return <p className="text-sm text-ink-muted">Seu papel não tem acesso a esta página.</p>;
  }
  return <>{children}</>;
}
