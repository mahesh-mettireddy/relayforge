import { createContext, type ReactNode, useContext } from "react";
import { type ApiClient, createApiClient } from "./client";

const defaultClient = createApiClient();
const ApiContext = createContext<ApiClient>(defaultClient);

export function ApiProvider({ client, children }: { client: ApiClient; children: ReactNode }) {
  return <ApiContext.Provider value={client}>{children}</ApiContext.Provider>;
}

export const useApi = (): ApiClient => useContext(ApiContext);
