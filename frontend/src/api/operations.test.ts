import { describe, expect, it } from "vitest";
import { ClientValidationError, toApiError } from "./errors";
import { fetchList, fetchOne, isJsonObject, objectField, QueryParamError, toActivationsQuery, toConnectorsQuery, toDiffQuery, toPoliciesQuery } from "./operations";
import { createApiClient } from "./client";
import { parseJsonObjectField } from "../pages/studio/kit";

describe("query parameter conversion", () => {
  it("converts declared parameters to the operation's types", () => {
    expect(toActivationsQuery({ limit: "25", cursor: "c", status: "ACTIVE", contract_id: "x" })).toEqual({ limit: 25, cursor: "c", status: "ACTIVE", contract_id: "x" });
    expect(toActivationsQuery({ limit: 5 })).toEqual({ limit: 5 });
  });

  it("rejects undeclared names and wrong types at runtime", () => {
    expect(() => toActivationsQuery({ bogus: "1" })).toThrow(QueryParamError);
    expect(() => toActivationsQuery({ limit: "abc" })).toThrow(QueryParamError);
    expect(() => toActivationsQuery({ limit: -1 })).toThrow(QueryParamError);
    expect(() => toActivationsQuery({ status: 3 })).toThrow(QueryParamError);
    expect(() => toDiffQuery({ from: "a" })).toThrow(QueryParamError);
  });

  it("checks enum values and sends revision numbers as integers", () => {
    expect(() => toActivationsQuery({ status: "BOGUS" })).toThrow(QueryParamError);
    expect(toConnectorsQuery({ protocol: "SQL", lifecycle_state: "SHADOW_READY" })).toEqual({ protocol: "SQL", lifecycle_state: "SHADOW_READY" });
    expect(() => toConnectorsQuery({ protocol: "sql" })).toThrow(QueryParamError);
    expect(toDiffQuery({ from: "2", to: 3 })).toEqual({ from: 2, to: 3 });
    expect(() => toDiffQuery({ from: "rev-p", to: "3" })).toThrow(QueryParamError);
    expect(toPoliciesQuery({ diff_from: "1" })).toEqual({ diff_from: 1 });
  });

  it("does not send a request when a parameter is invalid, and maps to a client error", () => {
    let sent = 0;
    const client = createApiClient("http://localhost", (() => (sent++, Promise.resolve(new Response("{}")))) as unknown as typeof fetch);
    const ac = new AbortController();
    expect(() => fetchList(client, "/v1/connectors", { limit: "x" }, undefined, ac.signal)).toThrow(QueryParamError);
    expect(() => fetchOne(client, "/v1/contracts/{id}/diff", { id: "c" }, { from: "a" }, ac.signal)).toThrow(QueryParamError);
    expect(sent).toBe(0);
    expect(toApiError(new QueryParamError("limit", "type")).display.kind).toBe("client");
  });
});

describe("objectField", () => {
  it("passes objects and rejects everything else instead of coercing to {}", () => {
    const o = { a: 1 };
    expect(objectField(o)).toBe(o);
    for (const bad of [[], [1], "x", 3, null, undefined, true]) {
      expect(() => objectField(bad)).toThrow(ClientValidationError);
    }
    expect(isJsonObject([])).toBe(false);
  });

  it("parseJsonObjectField gives an actionable message for non-objects and syntax errors", () => {
    expect(parseJsonObjectField("").value).toEqual({});
    expect(parseJsonObjectField('{"a":1}').value).toEqual({ a: 1 });
    expect(parseJsonObjectField("[1]").error).toMatch(/Must be a JSON object/);
    expect(parseJsonObjectField("null").error).toMatch(/Must be a JSON object/);
    expect(parseJsonObjectField('"s"').error).toMatch(/Must be a JSON object/);
    expect(parseJsonObjectField("{").error).toBe("Not valid JSON");
  });
});
