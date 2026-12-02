// TEST-ONLY. A local HTTP server that speaks the OpenAI chat-completions streaming wire format, so the provider adapter's
// protocol handling can run without a real provider or key. It is not a model and never ships (see image.test.ts).
// Nothing here proves live-provider behaviour. That is the ci-eval job (SPK-01, SPK-07).
import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { createModels, createProvider, type Model } from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";

export interface Seen {
  path: string;
  headers: IncomingMessage["headers"];
  body: Record<string, unknown>;
}
export type Script =
  | { kind: "text"; text: string; usage?: { prompt_tokens: number; completion_tokens: number } | null; finish?: string }
  | { kind: "http"; status: number; body?: string; headers?: Record<string, string> }
  | { kind: "hang" };

export async function startWire(script: () => Script) {
  const seen: Seen[] = [];
  const server: Server = createServer((req, res) => {
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => chunks.push(c));
    req.on("end", () => {
      seen.push({ path: req.url ?? "", headers: req.headers, body: JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}") as Record<string, unknown> });
      const s = script();
      if (s.kind === "hang") return; // never answers
      if (s.kind === "http") {
        res.writeHead(s.status, { "content-type": "application/json", ...(s.headers ?? {}) });
        return res.end(s.body ?? "{}");
      }
      res.writeHead(200, { "content-type": "text/event-stream" });
      const base = { id: "chatcmpl-test", object: "chat.completion.chunk", created: 1, model: "wire-model-reported" };
      const send = (o: unknown) => res.write(`data: ${JSON.stringify(o)}\n\n`);
      send({ ...base, choices: [{ index: 0, delta: { role: "assistant", content: "" }, finish_reason: null }] });
      send({ ...base, choices: [{ index: 0, delta: { content: s.text }, finish_reason: null }] });
      send({ ...base, choices: [{ index: 0, delta: {}, finish_reason: s.finish ?? "stop" }] });
      if (s.usage) send({ ...base, choices: [], usage: { ...s.usage, total_tokens: s.usage.prompt_tokens + s.usage.completion_tokens } });
      res.write("data: [DONE]\n\n");
      res.end();
    });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", () => r()));
  const host = `127.0.0.1:${(server.address() as AddressInfo).port}`;
  const model: Model<"openai-completions"> = {
    id: "wire-model", name: "wire test model", api: "openai-completions", provider: "wire-test", baseUrl: `http://${host}/v1`,
    reasoning: false, input: ["text"], cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }, contextWindow: 100000, maxTokens: 4096,
  };
  const models = createModels();
  models.setProvider(
    createProvider({
      id: "wire-test",
      name: "wire test",
      baseUrl: `http://${host}/v1`,
      auth: { apiKey: { name: "wire test", resolve: async () => ({ auth: {} }) } },
      models: [model],
      api: openAICompletionsApi(),
    }),
  );
  return { host, seen, models, close: () => server.close() };
}
