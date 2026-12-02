// Generates src/api/generated/schema.ts from an OpenAPI document.
// Spec path: first CLI argument, else $OPENAPI_SPEC, else openapi/bootstrap.openapi.json.
// After TASK-05 is integrated, point OPENAPI_SPEC at the verified contract exported by the backend.
import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

const spec = resolve(process.argv[2] ?? process.env.OPENAPI_SPEC ?? "openapi/bootstrap.openapi.json");
const out = resolve("src/api/generated/schema.ts");
mkdirSync(resolve("src/api/generated"), { recursive: true });
execFileSync("npx", ["openapi-typescript", spec, "-o", out], { stdio: "inherit" });
console.log(`generated ${out} from ${spec}`);
