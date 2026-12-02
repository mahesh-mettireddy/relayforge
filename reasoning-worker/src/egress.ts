/**
 * Egress guard for the provider adapter (DEP-06, ADR-16).
 *
 * The only outbound HTTP the gateway makes is the Pi library's provider call, and it goes through this fetch. A request is
 * refused unless its scheme and host match the single configured provider host. Redirects are refused, so a provider answer
 * cannot send the gateway to another host. The network-level control is the egress proxy (HTTPS_PROXY with the hostname
 * allowlist). This guard is the second, in-process control.
 */
export class EgressDenied extends Error {
  constructor() {
    super("egress denied: destination is not the configured provider host");
  }
}

export interface GuardOptions {
  /** `host` or `host:port` exactly as it appears in the provider base URL. */
  allowedHost: string;
  /** Production is always `https:`. Only tests that run a local wire-format server pass `http:`. */
  scheme?: "https:" | "http:";
  base?: typeof globalThis.fetch;
}

export function createGuardedFetch(opts: GuardOptions): typeof globalThis.fetch {
  const scheme = opts.scheme ?? "https:";
  const base = opts.base ?? globalThis.fetch;
  const allowed = opts.allowedHost.toLowerCase();
  return (input, init) => {
    let url: URL;
    try {
      url = new URL(typeof input === "string" || input instanceof URL ? input : (input as Request).url);
    } catch {
      throw new EgressDenied();
    }
    if (url.protocol !== scheme || url.host.toLowerCase() !== allowed || url.username !== "" || url.password !== "") throw new EgressDenied();
    return base(input, { ...init, redirect: "error" });
  };
}
