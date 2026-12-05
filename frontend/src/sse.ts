/**
 * Server-Sent Events parser for fetch() streams.
 *
 * The browser's EventSource cannot send a POST body or an Authorization header, so the answer
 * stream is read with fetch and parsed here. Follows the WHATWG rules that matter in practice:
 * lines end with LF, CRLF or CR (sse-starlette uses CRLF); a blank line ends an event; lines
 * starting with ":" are comments (keep-alive pings); several `data:` lines are joined with "\n";
 * one leading space after the colon is dropped. An event not closed by a blank line when the
 * stream ends is discarded, as the spec says.
 */

import type { AskEvent } from "./types";

export interface SseMessage {
  event: string;
  data: string;
}

export class SseParser {
  private buffer = "";
  private event = "";
  private data: string[] = [];
  private hasData = false;

  /** Feed the next piece of decoded text; returns the events completed by it. */
  feed(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const out: SseMessage[] = [];
    let start = 0;
    for (;;) {
      let end = -1;
      for (let i = start; i < this.buffer.length; i++) {
        const c = this.buffer[i];
        if (c === "\n" || c === "\r") {
          end = i;
          break;
        }
      }
      if (end === -1) break;
      // A "\r" at the very end may be the first half of "\r\n": wait for the next chunk.
      if (this.buffer[end] === "\r" && end === this.buffer.length - 1) break;
      const line = this.buffer.slice(start, end);
      start = end + 1;
      if (this.buffer[end] === "\r" && this.buffer[start] === "\n") start += 1;
      const message = this.line(line);
      if (message) out.push(message);
    }
    this.buffer = this.buffer.slice(start);
    return out;
  }

  private line(line: string): SseMessage | null {
    if (line === "") {
      const message = this.hasData ? { event: this.event || "message", data: this.data.join("\n") } : null;
      this.event = "";
      this.data = [];
      this.hasData = false;
      return message;
    }
    if (line.startsWith(":")) return null;
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") this.event = value;
    else if (field === "data") {
      this.data.push(value);
      this.hasData = true;
    }
    return null;
  }
}

/** Turn a raw message into a typed event; unknown names and malformed JSON are ignored. */
export function decodeEvent(message: SseMessage): AskEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(message.data);
  } catch {
    return null;
  }
  if (typeof data !== "object" || data === null) return null;
  switch (message.event) {
    case "meta":
    case "token":
    case "replace":
    case "verification":
    case "done":
    case "error":
      return { event: message.event, data } as AskEvent;
    default:
      return null;
  }
}
