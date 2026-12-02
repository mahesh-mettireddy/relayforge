// Generates src/api/generated/schema.ts from an OpenAPI document.
// Spec path: first CLI argument, else $OPENAPI_SPEC, else ../contracts/openapi.json (the public contract only; the internal gateway contract must never be used here).
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

const spec = resolve(process.argv[2] ?? process.env.OPENAPI_SPEC ?? "../contracts/openapi.json");
const out = resolve("src/api/generated/schema.ts");
mkdirSync(resolve("src/api/generated"), { recursive: true });
execFileSync("npx", ["openapi-typescript", spec, "-o", out], { stdio: "inherit" });
console.log(`generated ${out} from ${spec}`);
