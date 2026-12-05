import { describe, expect, it } from "vitest";
import { askReducer, citedPassageNumbers, initialState, type AskState } from "./askState";
import type { AskEvent, MetaEvent } from "./types";

const meta: MetaEvent = {
  filters: { tickers: ["NWRB"], fiscal_years: [2025], sections: [] },
  notes: ["note"],
  passages: [
    { n: 1, chunk_id: 9, ticker: "NWRB", company: "Northwind", fiscal_year: 2025, form_type: "10-K", section: "Item 7. MD&A", kind: "text", text: "x", url: "" },
  ],
  cached: false,
};

const run = (events: AskEvent[], from: AskState = askReducer(initialState, { type: "start", question: "q?" })) =>
  events.reduce((s, event) => askReducer(s, { type: "event", event }), from);

describe("askReducer", () => {
  it("starts loading with a clean slate", () => {
    const s = askReducer({ ...initialState, text: "old", error: "boom" }, { type: "start", question: "q?" });
    expect(s).toMatchObject({ status: "loading", question: "q?", text: "", error: null });
  });

  it("accumulates tokens and finishes with verification and done", () => {
    const s = run([
      { event: "meta", data: meta },
      { event: "token", data: { text: "Rev" } },
      { event: "token", data: { text: "enue [1]." } },
      { event: "verification", data: { passed: true, citations: [1], invalid_citations: [], has_citations: true, unsupported_numbers: [], checked_numbers: 0 } },
      { event: "done", data: { query_id: 3, refused: false, cached: false, tokens_used: 10, latency_ms: 20, cited_chunk_ids: [9], citations: [1] } },
    ]);
    expect(s.status).toBe("done");
    expect(s.text).toBe("Revenue [1].");
    expect(s.passages).toHaveLength(1);
    expect(s.filters?.tickers).toEqual(["NWRB"]);
    expect(citedPassageNumbers(s)).toEqual([1]);
  });

  it("replaces the text when the server rejects an unverified answer", () => {
    const s = run([{ event: "token", data: { text: "bad" } }, { event: "replace", data: { text: "refused" } }]);
    expect(s.text).toBe("refused");
  });

  it("keeps the partial answer when the stream reports an error", () => {
    const s = run([{ event: "token", data: { text: "partial" } }, { event: "error", data: { message: "LLM down" } }]);
    expect(s).toMatchObject({ status: "error", text: "partial", error: "LLM down" });
  });

  it("marks a cached answer from either the meta or the done event", () => {
    expect(run([{ event: "meta", data: { ...meta, cached: true } }]).cached).toBe(true);
    const s = run([{ event: "done", data: { query_id: null, refused: true, cached: true, tokens_used: 0, latency_ms: 1, cited_chunk_ids: [], citations: [] } }]);
    expect(s.cached).toBe(true);
  });

  it("stopping finishes an in-flight answer but leaves finished or failed ones alone", () => {
    expect(askReducer(run([{ event: "token", data: { text: "a" } }]), { type: "stopped" }).status).toBe("done");
    const failed = askReducer(initialState, { type: "fail", message: "x" });
    expect(askReducer(failed, { type: "stopped" }).status).toBe("error");
  });

  it("falls back to the verification citations before done arrives", () => {
    const s = run([{ event: "verification", data: { passed: false, citations: [2, 1], invalid_citations: [], has_citations: true, unsupported_numbers: ["9"], checked_numbers: 3 } }]);
    expect(citedPassageNumbers(s)).toEqual([2, 1]);
    expect(citedPassageNumbers(initialState)).toEqual([]);
  });
});
