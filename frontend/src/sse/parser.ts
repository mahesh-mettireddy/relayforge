export interface SseMessage {
  id?: string;
  event: string;
  data: string;
}

/**
 * Incremental parser for text/event-stream. Comment lines (": keepalive") and `retry:` hints are consumed
 * and never produce a message. Feed decoded text chunks in order.
 */
export class SseParser {
  private buffer = "";
  private id: string | undefined;
  private event = "";
  private data: string[] = [];
  /** Last `retry:` hint in milliseconds, if the server sent one. */
  retryMs: number | undefined;

  push(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const out: SseMessage[] = [];
    let idx: number;
    while ((idx = this.buffer.search(/\r\n|\n|\r/)) >= 0) {
      const m = /^(\r\n|\n|\r)/.exec(this.buffer.slice(idx));
      const eol = m ? m[0].length : 1;
      // A lone CR at the very end may be the first half of CRLF. Wait for more input.
      if (this.buffer[idx] === "\r" && idx + 1 === this.buffer.length) break;
      const line = this.buffer.slice(0, idx);
      this.buffer = this.buffer.slice(idx + eol);
      const msg = this.line(line);
      if (msg) out.push(msg);
    }
    return out;
  }

  private line(line: string): SseMessage | undefined {
    if (line === "") {
      if (this.data.length === 0) {
        this.event = "";
        return undefined;
      }
      const msg: SseMessage = { event: this.event || "message", data: this.data.join("\n"), ...(this.id !== undefined ? { id: this.id } : {}) };
      this.event = "";
      this.data = [];
      return msg;
    }
    if (line.startsWith(":")) return undefined;
    const colon = line.indexOf(":");
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "id") this.id = value;
    else if (field === "event") this.event = value;
    else if (field === "data") this.data.push(value);
    else if (field === "retry" && /^\d+$/.test(value)) this.retryMs = Number(value);
    return undefined;
  }
}
