"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "./api";

export type Resource<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
};

type State<T> = { data: T | null; error: string | null; loading: boolean };

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "Falha ao carregar os dados.";
}

/** Carrega um recurso GET da API com estados de carregamento e erro. */
export function useResource<T>(path: string | null): Resource<T> {
  const [state, setState] = useState<State<T>>({
    data: null,
    error: null,
    loading: path !== null,
  });

  // Carga inicial: o estado só muda no callback assíncrono (sem setState síncrono no efeito).
  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path).then(
      (data) => !cancelled && setState({ data, error: null, loading: false }),
      (e) => !cancelled && setState((s) => ({ ...s, error: message(e), loading: false })),
    );
    return () => {
      cancelled = true;
    };
  }, [path]);

  // Recarga sob demanda (após uma ação do usuário).
  const reload = useCallback(async () => {
    if (path === null) return;
    setState((s) => ({ ...s, loading: true }));
    try {
      const data = await api<T>(path);
      setState({ data, error: null, loading: false });
    } catch (e) {
      setState((s) => ({ ...s, error: message(e), loading: false }));
    }
  }, [path]);

  return { ...state, reload };
}
