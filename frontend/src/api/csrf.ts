/** The identity service sets this cookie readable (not HttpOnly). It grants nothing without the session cookie. */
export const CSRF_COOKIE = "__Host-rf_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
export const SAFE_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "OPTIONS"]);

/** Reads the CSRF token from a cookie string. Returns null when absent. The value is never logged or stored. */
export function readCsrfToken(cookies: string = typeof document === "undefined" ? "" : document.cookie): string | null {
  for (const part of cookies.split(";")) {
    const eq = part.indexOf("=");
    if (eq < 0) continue;
    if (part.slice(0, eq).trim() === CSRF_COOKIE) {
      const raw = part.slice(eq + 1).trim();
      try {
        return decodeURIComponent(raw) || null;
      } catch {
        return null;
      }
    }
  }
  return null;
}
