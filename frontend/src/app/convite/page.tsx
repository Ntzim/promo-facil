"use client";

import Link from "next/link";
import { Suspense, use, useEffect, useState } from "react";
import { browser } from "react-dom";

import { Alert, Button, Field, Input, LoadingBlock } from "@/components/ui";
import { ApiError, api } from "@/lib/api";

/**
 * Aceite de convite. O token vem no fragmento da URL (/convite#token=...):
 * fragmentos não são enviados ao servidor, então o token não aparece em logs de acesso.
 */
export default function AcceptInvitationPage() {
  return (
    <div className="flex min-h-dvh items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <h1 className="mb-1 text-xl font-semibold">Aceitar convite</h1>
        <p className="mb-6 text-sm text-ink-muted">
          Defina seu nome e senha. Se você já tem conta no PromoFacil com este e-mail, informe a
          senha atual.
        </p>
        <Suspense fallback={<LoadingBlock />}>
          <InvitationForm />
        </Suspense>
      </div>
    </div>
  );
}

function InvitationForm() {
  // O token só existe no navegador (fragmento da URL): renderiza só no cliente.
  use(browser("O token do convite fica no fragmento da URL, disponível só no navegador."));
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("token"));
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  useEffect(() => {
    // Remove o token da barra de endereço e do histórico.
    history.replaceState(null, "", window.location.pathname);
  }, []);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (password !== confirm) {
      setError("As senhas não conferem.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api("/auth/invitations/accept", {
        method: "POST",
        auth: false,
        body: { token, full_name: fullName, password },
      });
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Não foi possível aceitar o convite.");
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div className="space-y-4">
        <Alert tone="success">Convite aceito. Agora é só entrar.</Alert>
        <Link href="/login" className="text-sm font-medium text-brand-700 hover:underline">
          Ir para o login
        </Link>
      </div>
    );
  }
  if (!token) {
    return (
      <Alert>Link de convite inválido ou incompleto. Peça um novo convite ao administrador.</Alert>
    );
  }
  return (
    <form onSubmit={onSubmit} className="space-y-4 rounded-lg border border-line bg-surface p-6">
      {error && <Alert>{error}</Alert>}
      <Field label="Nome completo" htmlFor="name">
        <Input
          id="name"
          required
          minLength={2}
          maxLength={120}
          autoComplete="name"
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
        />
      </Field>
      <Field label="Senha" htmlFor="password" hint="Mínimo de 10 caracteres.">
        <Input
          id="password"
          type="password"
          required
          minLength={10}
          maxLength={128}
          autoComplete="new-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <Field label="Confirmar senha" htmlFor="confirm">
        <Input
          id="confirm"
          type="password"
          required
          autoComplete="new-password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </Field>
      <Button type="submit" className="w-full" loading={busy}>
        Aceitar convite
      </Button>
    </form>
  );
}
