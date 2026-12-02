import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { type ApiClient } from "./api/client";
import { ApiProvider } from "./api/context";
import { shouldRetry } from "./api/errors";
import { SessionProvider } from "./auth/session";
import { ThemeProvider } from "./theme/theme";

// UI-02: the browser holds a cache only. Definite 4xx answers are never retried; network and 5xx errors are, with a cap.
export const createQueryClient = () =>
  new QueryClient({ defaultOptions: { queries: { retry: shouldRetry, refetchOnWindowFocus: false } } });

export function AppProviders({ children, queryClient, client, fetchImpl }: { children: ReactNode; queryClient: QueryClient; client?: ApiClient; fetchImpl?: typeof fetch }) {
  const inner = (
    <QueryClientProvider client={queryClient}>
      <SessionProvider {...(fetchImpl ? { fetchImpl } : {})}>{children}</SessionProvider>
    </QueryClientProvider>
  );
  return <ThemeProvider>{client ? <ApiProvider client={client}>{inner}</ApiProvider> : inner}</ThemeProvider>;
}
