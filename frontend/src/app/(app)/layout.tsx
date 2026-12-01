import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { LoadingBlock } from "@/components/ui";

// O shell usa usePathname (menu ativo). Em rotas com parâmetro dinâmico (/produtos/[id]),
// o pathname só é conhecido na requisição: com Cache Components isso exige Suspense.
export default function AuthenticatedLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-dvh items-center justify-center">
          <LoadingBlock />
        </div>
      }
    >
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
