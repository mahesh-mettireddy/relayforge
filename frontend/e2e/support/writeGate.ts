import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

// The write capability gate (ADR-22, TASK-41) as the browser guard sees it. The decision is made by
// backend/src/relayforge/forge/write_gate.py through scripts/ci/check_write_gate.py from the committed evidence file
// docs/evidence/status_overrides.csv. This module never decides it. `open: null` means the state could not be read,
// and the guard treats that as "not confirmed closed", so a broken reader can never hide an L2 skip as GATED.

export interface WriteGateState {
  open: boolean | null;
  reasons: string[];
}

export function parseGateOutput(output: string): WriteGateState {
  const head = /^write capability gate: (OPEN|CLOSED);/m.exec(output);
  if (!head) return { open: null, reasons: ["the gate checker printed no state"] };
  const reasons = output.split("\n").filter((line) => /^ {2}\S/.test(line)).map((line) => line.trim());
  return { open: head[1] === "OPEN", reasons };
}

let cached: WriteGateState | undefined;

export function readWriteGate(): WriteGateState {
  if (cached) return cached;
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
  try {
    const out = execFileSync("python3", [path.join(root, "scripts/ci/check_write_gate.py"), "--root", root], {
      encoding: "utf8", timeout: 20_000, stdio: ["ignore", "pipe", "ignore"],
    });
    cached = parseGateOutput(out);
  } catch {
    cached = { open: null, reasons: ["the gate checker could not run"] };
  }
  return cached;
}

/** One line for a GATED reason: the gate state and the first missing evidence, never a claim of success. */
export function gateReason(task: string, gate: WriteGateState): string {
  const why = gate.reasons.slice(0, 3).join("; ") || "no evidence";
  return `GATED (${task}, L2): the write gate is CLOSED per docs/evidence/status_overrides.csv (${why})`;
}
