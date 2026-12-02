import { ConfigError, loadProviderSettings, parseSettings } from "./config.js";
import { PiProvider } from "./provider.js";
import { createGateway } from "./server.js";

try {
  const settings = parseSettings(process.env);
  const cfg = loadProviderSettings(process.env);
  const provider = cfg ? new PiProvider(cfg) : undefined;
  const server = createGateway({ settings, now: () => Date.now(), ...(provider ? { provider } : {}), log: (e) => console.log(JSON.stringify(e)) });
  server.listen(settings.port, "0.0.0.0");
  // Log facts only. Never log secrets, request content or file contents.
  console.log(JSON.stringify({ level: "info", msg: "gateway started", provider_credential: settings.providerKeyConfigured ? "configured" : "absent", provider_integration: provider ? "ready" : "not_implemented" }));
} catch (e) {
  // Missing or invalid configuration fails explicitly at startup (INV-20, RF-A04).
  const problems = e instanceof ConfigError ? e.problems : ["unexpected startup error"];
  console.error(JSON.stringify({ level: "fatal", msg: "invalid configuration", problems }));
  process.exit(1);
}
