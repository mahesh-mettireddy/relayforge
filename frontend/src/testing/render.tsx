import { QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { AppProviders } from "../AppProviders";
import { createApiClient } from "../api/client";
import { routes } from "../routes/router";

/** Renders the real routes with the real providers against a fake fetch. Retries are off so failures show at once. */
export function renderApp(path: string, fetchImpl: typeof fetch) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const client = createApiClient("http://localhost", fetchImpl, () => "csrf-synthetic");
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const view = render(
    <AppProviders queryClient={queryClient} client={client} fetchImpl={fetchImpl}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
  return { router, queryClient, ...view };
}
