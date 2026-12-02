import { existsSync, readFileSync } from "node:fs";
import { createGateway } from "./server.js";

function requiredFile(envName: string): Buffer {
  const path = process.env[envName];
  if (!path || !existsSync(path)) {
    // Missing configuration fails explicitly (INV-20).
    console.error(JSON.stringify({ level: "fatal", msg: "missing required secret file", env: envName }));
    process.exit(1);
  }
  return readFileSync(path);
}

const tokenSecret = requiredFile("GATEWAY_TOKEN_SECRET_FILE");
const keyPath = process.env["MODEL_PROVIDER_KEY_FILE"];
const providerConfigured = Boolean(keyPath && existsSync(keyPath) && readFileSync(keyPath).length > 0);

const server = createGateway({
  tokenSecret,
  providerConfigured,
  maxBodyBytes: Number(process.env["GATEWAY_MAX_BODY_BYTES"] ?? 262_144),
  limits: { maxCapabilities: 64, maxSections: 32, maxSectionChars: 65_536 },
  maxConcurrent: Number(process.env["GATEWAY_MAX_CONCURRENT"] ?? 4),
  now: () => Date.now(),
});
server.listen(Number(process.env["PORT"] ?? 8081), "0.0.0.0");
console.log(JSON.stringify({ level: "info", msg: "gateway started", model_available: providerConfigured }));
