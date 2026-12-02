import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { ReplayCache, verifyServiceToken } from "../src/auth.js";
import { NOW_S, SECRET, goodClaims, policy, sign } from "./helpers.js";

const check = (token: string | undefined, p = policy(), replay = new ReplayCache(), now = NOW_S) =>
  verifyServiceToken(token === undefined ? undefined : `Bearer ${token}`, p, replay, now);

describe("service token verification (SEC-91, API-G-01)", () => {
  it("accepts a valid token from an authorized worker", () => {
    expect(check(sign(goodClaims()))).toEqual({ ok: true, subject: "worker-1" });
  });

  it("accepts the token issued by the Python worker side (cross-language vector)", () => {
    const v = JSON.parse(readFileSync(new URL("../../tests/fixtures/service_token_vectors.json", import.meta.url), "utf8"));
    const p = policy({ keys: new Map([["current", Buffer.from(v.secret)]]) });
    expect(check(v.token, p, new ReplayCache(), v.now)).toEqual({ ok: true, subject: "worker-1" });
  });

  it.each([
    ["no header", undefined],
    ["wrong scheme", "Basic abc"],
  ])("rejects %s", (_n, header) => {
    expect(verifyServiceToken(header, policy(), new ReplayCache(), NOW_S)).toMatchObject({ ok: false, status: 401 });
  });

  it.each([
    ["wrong secret", () => sign(goodClaims(), { secret: Buffer.from("another-secret-another-secret-00000000") }), 401],
    ["alg none", () => sign(goodClaims(), { header: { alg: "none", typ: "JWT" } }), 401],
    ["alg HS512", () => sign(goodClaims(), { header: { alg: "HS512", typ: "JWT" } }), 401],
    ["unknown kid", () => sign(goodClaims(), { header: { alg: "HS256", kid: "other" } }), 401],
    ["wrong audience", () => sign(goodClaims({ aud: "other" })), 401],
    ["wrong issuer", () => sign(goodClaims({ iss: "someone" })), 401],
    ["expired", () => sign(goodClaims({ iat: NOW_S - 120, exp: NOW_S - 60 })), 401],
    ["exp equals now", () => sign(goodClaims({ exp: NOW_S, iat: NOW_S - 10 })), 401],
    ["lifetime 61 s", () => sign(goodClaims({ exp: NOW_S + 61 })), 401],
    ["exp before iat", () => sign(goodClaims({ iat: NOW_S, exp: NOW_S - 1 })), 401],
    ["exp equals iat", () => sign(goodClaims({ iat: NOW_S, exp: NOW_S })), 401],
    ["iat in the future", () => sign(goodClaims({ iat: NOW_S + 30, exp: NOW_S + 60 })), 401],
    ["fractional exp", () => sign(goodClaims({ exp: NOW_S + 30.5 })), 401],
    ["string exp", () => sign(goodClaims({ exp: String(NOW_S + 30) })), 401],
    ["unsafe integer exp", () => sign(goodClaims({ exp: 2 ** 60 })), 401],
    ["negative iat", () => sign(goodClaims({ iat: -5 })), 401],
    ["NaN style null exp", () => sign(goodClaims({ exp: null })), 401],
    ["short jti", () => sign(goodClaims({ jti: "abc" })), 401],
    ["missing jti", () => sign(goodClaims({ jti: undefined })), 401],
    ["empty subject", () => sign(goodClaims({ sub: "" })), 401],
    ["wrong operation", () => sign(goodClaims({ op: "admin:everything" })), 403],
    ["subject not an authorized worker", () => sign(goodClaims({ sub: "intruder" })), 403],
  ])("rejects %s", (_n, make, status) => {
    expect(check(make())).toMatchObject({ ok: false, status });
  });

  it("rejects malformed, oversized and non-canonical encodings", () => {
    const good = sign(goodClaims());
    const [h, p, s] = good.split(".") as [string, string, string];
    const cases = [
      `${h}.${p}`, `${h}.${p}.${s}.x`, `${h}.${p}.`, "..", "a.b.c",
      `${h}.${p}.${s}=`,                               // padding
      `${h}.${p} .${s}`,                               // whitespace
      `${h}.${Buffer.from("[]").toString("base64url")}.${s}`, // payload is not an object
      sign(goodClaims(), { rawPayload: Buffer.from("{bad json").toString("base64url") }),
      sign(goodClaims(), { rawHeader: `${Buffer.from(JSON.stringify({ alg: "HS256" })).toString("base64url")}A` }),
      `${h}.${p}.${"A".repeat(3000)}`,                 // oversize
    ];
    for (const t of cases) expect(check(t), t.slice(0, 40)).toMatchObject({ ok: false, status: 401 });
  });

  it("accepts the previous key during rotation and rejects it after it is dropped", () => {
    const oldKey = Buffer.from("previous-secret-previous-secret-1234567");
    const t = sign(goodClaims(), { secret: oldKey, header: { alg: "HS256", typ: "JWT", kid: "previous" } });
    const during = policy({ keys: new Map([["current", SECRET], ["previous", oldKey]]) });
    expect(check(t, during).ok).toBe(true);
    expect(check(t, policy()).ok).toBe(false);
  });

  it("replay semantics: a token id is accepted once per process inside its lifetime", () => {
    const replay = new ReplayCache();
    const t = sign(goodClaims({ jti: "unique-token-id-1" }));
    expect(check(t, policy(), replay).ok).toBe(true);
    expect(check(t, policy(), replay)).toMatchObject({ ok: false, status: 401, reason: "REPLAY" });
    expect(check(sign(goodClaims({ jti: "unique-token-id-2" })), policy(), replay).ok).toBe(true);
  });

  it("replay cache refuses new ids when full of live entries and never evicts a live one", () => {
    const replay = new ReplayCache(2);
    expect(replay.accept("id-aaaaaaaa", NOW_S + 10, NOW_S)).toBe("ok");
    expect(replay.accept("id-bbbbbbbb", NOW_S + 20, NOW_S)).toBe("ok");
    expect(replay.accept("id-cccccccc", NOW_S + 30, NOW_S)).toBe("full");
    expect(replay.accept("id-aaaaaaaa", NOW_S + 10, NOW_S)).toBe("replay"); // live entries survive the full cache
    expect(replay.accept("id-cccccccc", NOW_S + 70, NOW_S + 15)).toBe("ok"); // first entry expired
  });

  it("removes expired entries anywhere in the cache before refusing at capacity (mixed lifetimes)", () => {
    const replay = new ReplayCache(3);
    // Insertion order is not expiry order: the long-lived entry comes first and sits in front of the short ones.
    expect(replay.accept("long-lived-1", NOW_S + 60, NOW_S)).toBe("ok");
    expect(replay.accept("short-lived-1", NOW_S + 5, NOW_S)).toBe("ok");
    expect(replay.accept("short-lived-2", NOW_S + 6, NOW_S)).toBe("ok");
    expect(replay.accept("new-id-before-expiry", NOW_S + 50, NOW_S + 4)).toBe("full");
    expect(replay.accept("new-id-after-expiry", NOW_S + 70, NOW_S + 10)).toBe("ok");
    expect(replay.size).toBe(2);
    expect(replay.accept("long-lived-1", NOW_S + 60, NOW_S + 10)).toBe("replay");
  });

  it("stays bounded under sustained load with expiring tokens", () => {
    const replay = new ReplayCache(50);
    for (let i = 0; i < 2000; i += 1) {
      const now = NOW_S + i; // one token per second, lifetimes 1 to 31 s: at most 31 live ids
      expect(replay.accept(`load-id-${i}`, now + 1 + (i % 7) * 5, now)).toBe("ok");
      expect(replay.size).toBeLessThanOrEqual(50);
    }
  });

  it("reports a full replay cache as 503, distinct from a replay (401) and from bad credentials", () => {
    const replay = new ReplayCache(1);
    expect(check(sign(goodClaims({ jti: "capacity-fill-1" })), policy(), replay).ok).toBe(true);
    expect(check(sign(goodClaims({ jti: "capacity-fill-2" })), policy(), replay)).toEqual({ ok: false, status: 503, reason: "REPLAY_CACHE_FULL" });
  });

  it("never echoes token content in the result", () => {
    const r = check(sign(goodClaims({ sub: "intruder-secret-name" })));
    expect(JSON.stringify(r)).not.toContain("intruder-secret-name");
  });
});
