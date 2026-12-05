import { describe, expect, it } from "vitest";
import { decodeEvent, SseParser } from "./sse";

const stream =
  'event: meta\r\ndata: {"cached":false}\r\n\r\n' +
  ": ping\r\n\r\n" +
  'event: token\r\ndata: {"text":"Hello"}\r\n\r\n' +
  'event: done\r\ndata: {"refused":false}\r\n\r\n';

describe("SseParser", () => {
  it("parses CRLF-framed events as sse-starlette sends them and skips comments", () => {
    const events = new SseParser().feed(stream);
    expect(events.map((e) => e.event)).toEqual(["meta", "token", "done"]);
    expect(events[1]?.data).toBe('{"text":"Hello"}');
  });

  it("gives the same result however the bytes are chunked, even one character at a time", () => {
    const whole = new SseParser().feed(stream);
    for (const size of [1, 2, 3, 5, 7, 13]) {
      const parser = new SseParser();
      const got = [];
      for (let i = 0; i < stream.length; i += size) got.push(...parser.feed(stream.slice(i, i + size)));
      expect(got).toEqual(whole);
    }
  });

  it("does not treat a CR at the end of a chunk followed by LF as two line breaks", () => {
    const parser = new SseParser();
    const got = [...parser.feed("event: a\r"), ...parser.feed("\ndata: 1\r"), ...parser.feed("\n\r"), ...parser.feed("\n")];
    expect(got).toEqual([{ event: "a", data: "1" }]);
  });

  it("accepts LF-only and CR-only line endings", () => {
    expect(new SseParser().feed("event: a\ndata: 1\n\n")).toEqual([{ event: "a", data: "1" }]);
    // A CR at the very end is held back (it might be half of CRLF), so the event completes once more data follows.
    expect(new SseParser().feed("event: a\rdata: 1\r\revent: b\r")).toEqual([{ event: "a", data: "1" }]);
  });

  it("joins multiple data lines, defaults the event name and drops one leading space only", () => {
    expect(new SseParser().feed("data: a\ndata:  b\n\n")).toEqual([{ event: "message", data: "a\n b" }]);
    expect(new SseParser().feed("data:x\n\n")).toEqual([{ event: "message", data: "x" }]);
  });

  it("discards an event that was never terminated and events without data", () => {
    const parser = new SseParser();
    expect(parser.feed("event: a\ndata: 1\n")).toEqual([]);
    expect(new SseParser().feed("event: lonely\n\n")).toEqual([]);
  });

  it("keeps state across feeds so one event can span many chunks", () => {
    const parser = new SseParser();
    expect(parser.feed('event: token\ndata: {"te')).toEqual([]);
    expect(parser.feed('xt":"hi"}\n')).toEqual([]);
    expect(parser.feed("\n")).toEqual([{ event: "token", data: '{"text":"hi"}' }]);
  });
});

describe("decodeEvent", () => {
  it("decodes known events", () => {
    expect(decodeEvent({ event: "token", data: '{"text":"x"}' })).toEqual({ event: "token", data: { text: "x" } });
  });
  it("ignores unknown events, malformed JSON and non-objects", () => {
    expect(decodeEvent({ event: "mystery", data: "{}" })).toBeNull();
    expect(decodeEvent({ event: "token", data: "{oops" })).toBeNull();
    expect(decodeEvent({ event: "token", data: "42" })).toBeNull();
    expect(decodeEvent({ event: "token", data: "null" })).toBeNull();
  });
});
