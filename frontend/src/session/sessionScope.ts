import type { QueryClient } from "@tanstack/react-query";

/**
 * Owns everything that must not survive a workspace or identity change (UI-49, SEC-28, THR-33):
 * in-flight requests, open SSE streams, the query cache and any registered sensitive state.
 * It holds no token and no tenant data itself.
 */
export class SessionScope {
  private controller = new AbortController();
  private readonly closers = new Set<() => void>();
  private readonly clearers = new Set<() => void>();
  private generation = 0;
  /** Workspace requested by the user. Kept in memory only and never persisted. */
  private requested: string | undefined;

  get requestedWorkspace(): string | undefined {
    return this.requested;
  }

  requestWorkspace(id: string | undefined): void {
    this.requested = id;
  }

  constructor(private readonly queryClient: QueryClient) {}

  /** Signal for the current generation. Every API request is linked to it. */
  get signal(): AbortSignal {
    return this.controller.signal;
  }

  /** Increments on every reset. */
  get epoch(): number {
    return this.generation;
  }

  /** Registers an open stream. The returned function unregisters it. */
  registerStream(close: () => void): () => void {
    this.closers.add(close);
    return () => this.closers.delete(close);
  }

  /** Registers a callback that clears sensitive component or module state on reset. */
  registerClear(clear: () => void): () => void {
    this.clearers.add(clear);
    return () => this.clearers.delete(clear);
  }

  /** Cancels requests, closes streams, purges the cache and clears registered state. */
  reset(): void {
    this.controller.abort();
    this.controller = new AbortController();
    this.generation += 1;
    for (const close of [...this.closers]) close();
    this.closers.clear();
    void this.queryClient.cancelQueries();
    this.queryClient.getMutationCache().clear();
    this.queryClient.clear();
    for (const clear of [...this.clearers]) clear();
  }
}
