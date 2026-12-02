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

/** Synchronous 53-bit string hash (cyrb53). Only the fallback when SubtleCrypto is missing. */
function cyrb53(str: string, seed: number): number {
  let h1 = 0xdeadbeef ^ seed;
  let h2 = 0x41c6ce57 ^ seed;
  for (let i = 0; i < str.length; i++) {
    const ch = str.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return 4294967296 * (2097151 & h2) + (h1 >>> 0);
}

/**
 * One-way fingerprint of a request intent (workspace, method, URL, If-Match, body). The body is hashed and
 * never retained, so a retry gets the same key without the store holding request content.
 */
export async function fingerprintIntent(parts: readonly string[]): Promise<string> {
  const text = parts.join("\u0000");
  const subtle = globalThis.crypto?.subtle;
  if (subtle) {
    const digest = await subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(digest), (x) => x.toString(16).padStart(2, "0")).join("");
  }
  return `${cyrb53(text, 1).toString(16)}${cyrb53(text, 2).toString(16)}${text.length.toString(16)}`;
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
