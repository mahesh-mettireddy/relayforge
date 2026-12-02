/** RFC 4122 v4 id from the platform CSPRNG. Fails closed when no secure source exists. */
export function newIdempotencyKey(): string {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  if (typeof c?.getRandomValues !== "function")
    throw new Error("No secure random source is available for Idempotency-Key");
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40;
  b[8] = (b[8]! & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/** True when the server answered definitively, so the same key must not be reused for a different attempt. */
export const isDefinitiveResponse = (status: number): boolean =>
  status < 500 && status !== 408 && status !== 429;

export const INTENT_MAX_ENTRIES = 200;
export const INTENT_TTL_MS = 15 * 60 * 1000;

/** Thrown when SHA-256 is unavailable (SubtleCrypto needs a secure context). The request is not sent. */
export class SecureContextRequiredError extends Error {
  constructor() {
    super("This page cannot protect repeated submissions because the browser has no SubtleCrypto here. Open the console over HTTPS (or http://localhost) and try again. Nothing was sent.");
    this.name = "SecureContextRequiredError";
  }
}

/**
 * One-way SHA-256 fingerprint of a request intent (workspace, method, URL, If-Match, body). The body is hashed and
 * never retained, so a retry gets the same key without the store holding request content. There is no weaker
 * fallback: without SubtleCrypto this throws SecureContextRequiredError.
 */
export async function fingerprintIntent(parts: readonly string[]): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle || typeof subtle.digest !== "function") throw new SecureContextRequiredError();
  const digest = await subtle.digest("SHA-256", new TextEncoder().encode(parts.join("\u0000")));
  return Array.from(new Uint8Array(digest), (x) => x.toString(16).padStart(2, "0")).join("");
}

export interface IntentKeyOptions {
  maxEntries?: number;
  ttlMs?: number;
  now?: () => number;
}

/**
 * Intent keys. A user intent is identified by a fingerprint of method, URL, If-Match and body. A retry of the
 * same intent after a network error, timeout or 5xx reuses the first key so the server replays instead of
 * repeating. The key is dropped after a definitive response. The store holds fingerprints only, is capped
 * (least recently used entries are evicted), expires entries after a TTL, and is cleared on logout and
 * workspace change.
 */
export function createIntentKeys(options: IntentKeyOptions = {}) {
  const max = options.maxEntries ?? INTENT_MAX_ENTRIES;
  const ttl = options.ttlMs ?? INTENT_TTL_MS;
  const now = options.now ?? Date.now;
  const pending = new Map<string, { key: string; expires: number }>();
  const prune = () => {
    const t = now();
    for (const [k, v] of pending) if (v.expires <= t) pending.delete(k);
  };
  return {
    /** Returns the key to send for this request, creating one for a new intent. */
    keyFor(fingerprint: string, proposed: string): string {
      prune();
      const existing = pending.get(fingerprint);
      if (existing) {
        pending.delete(fingerprint);
        pending.set(fingerprint, existing);
        return existing.key;
      }
      pending.set(fingerprint, { key: proposed, expires: now() + ttl });
      while (pending.size > max) pending.delete(pending.keys().next().value as string);
      return proposed;
    },
    settle(fingerprint: string, status: number): void {
      if (isDefinitiveResponse(status)) pending.delete(fingerprint);
    },
    clear(): void {
      pending.clear();
    },
    get size() {
      return pending.size;
    },
  };
}

export type IntentKeys = ReturnType<typeof createIntentKeys>;
