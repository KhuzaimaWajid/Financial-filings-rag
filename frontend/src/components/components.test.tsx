import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { initialState, type AskState } from "../askState";
import { answerNumberSet } from "../citations";
import type { Passage } from "../types";
import { AnswerView } from "./AnswerView";
import { AskForm } from "./AskForm";
import { PassagePanel } from "./PassagePanel";

const textPassage: Passage = {
  n: 1, chunk_id: 11, ticker: "NWRB", company: "Northwind Robotics, Inc.", fiscal_year: 2025, form_type: "10-K",
  section: "Item 7. MD&A", kind: "text", url: "https://www.sec.gov/Archives/x.htm",
  text: "Revenue increased 18% to $842.6 million in fiscal 2025.\n\nGross margin improved to 41.3%.",
};
const tablePassage: Passage = {
  n: 2, chunk_id: 12, ticker: "NWRB", company: "Northwind Robotics, Inc.", fiscal_year: 2025, form_type: "10-K",
  section: "Item 7. MD&A", kind: "table", url: "fixture://nwrb.htm",
  text: "Table: Revenue by category\n2025 | 2024\nSubscriptions | $312.4 | $238.0",
};

function answered(overrides: Partial<AskState> = {}): AskState {
  return {
    ...initialState, status: "done", question: "What was revenue?", text: "Revenue was $842.6 million [1].",
    passages: [textPassage, tablePassage],
    verification: { passed: true, citations: [1], invalid_citations: [], has_citations: true, unsupported_numbers: [], checked_numbers: 1 },
    done: { query_id: 1, refused: false, cached: false, tokens_used: 120, latency_ms: 1500, cited_chunk_ids: [11], citations: [1] },
    ...overrides,
  };
}

describe("AnswerView", () => {
  it("renders clickable citation chips and a green check when verification passed", () => {
    const html = renderToStaticMarkup(<AnswerView state={answered()} active={null} onCite={() => {}} />);
    expect(html.includes('aria-label="Show source passage 1"')).toBe(true);
    expect(html.includes("banner ok")).toBe(true);
    expect(html.includes("1.5 s")).toBe(true);
    expect(html.includes("unsupported")).toBe(false);
  });

  it("flags numbers the server could not verify and explains why", () => {
    const state = answered({
      text: "Revenue was $999 million [1].",
      verification: { passed: false, citations: [1], invalid_citations: [], has_citations: true, unsupported_numbers: ["999"], checked_numbers: 1 },
    });
    const html = renderToStaticMarkup(<AnswerView state={state} active={1} onCite={() => {}} />);
    expect(html.includes('<mark class="unsupported"')).toBe(true);
    expect(html.includes(">999</mark>")).toBe(true);
    expect(html.includes("Could not fully verify")).toBe(true);
    expect(html.includes("cite on")).toBe(true);
  });

  it("disables a citation that points at a passage which does not exist", () => {
    const state = answered({ text: "Something [7]." });
    const html = renderToStaticMarkup(<AnswerView state={state} active={null} onCite={() => {}} />);
    expect(html.includes("Passage 7 does not exist")).toBe(true);
    expect(html.includes("disabled")).toBe(true);
  });

  it("shows a refusal without a verification banner", () => {
    const state = answered({
      text: "I could not find this in the filings.", verification: null,
      done: { query_id: 2, refused: true, cached: false, tokens_used: 0, latency_ms: 300, cited_chunk_ids: [], citations: [] },
    });
    const html = renderToStaticMarkup(<AnswerView state={state} active={null} onCite={() => {}} />);
    expect(html.includes("text refused")).toBe(true);
    expect(html.includes("banner")).toBe(false);
  });

  it("shows errors and the idle hint", () => {
    expect(renderToStaticMarkup(<AnswerView state={{ ...initialState, status: "error", question: "q?", error: "Too many questions." }} active={null} onCite={() => {}} />).includes("Too many questions.")).toBe(true);
    expect(renderToStaticMarkup(<AnswerView state={initialState} active={null} onCite={() => {}} />).includes("cite the passages")).toBe(true);
  });
});

describe("PassagePanel", () => {
  const numbers = answerNumberSet("Revenue was $842.60 million and subscriptions $312.4 million [1][2].");

  it("renders tables as tables and highlights numbers that appear in the answer", () => {
    const html = renderToStaticMarkup(
      <PassagePanel passages={[textPassage, tablePassage]} cited={[1, 2]} active={2} answerNumbers={numbers} onSelect={() => {}} waiting={false} />,
    );
    expect(html.includes("<caption>Revenue by category</caption>")).toBe(true);
    expect(html.includes('<mark class="hit">312.4</mark>')).toBe(true);
    expect(html.includes('<mark class="hit">842.6</mark>')).toBe(true);
    expect(html.includes("passage active")).toBe(true);
  });

  it("links to SEC.gov only for real http(s) URLs and marks uncited passages", () => {
    const html = renderToStaticMarkup(
      <PassagePanel passages={[textPassage, tablePassage]} cited={[1]} active={null} answerNumbers={new Set()} onSelect={() => {}} waiting={false} />,
    );
    expect(html.split("SEC.gov").length - 1).toBe(1);
    expect(html.includes("fixture://")).toBe(false);
    expect(html.includes("not cited")).toBe(true);
  });

  it("explains itself when empty", () => {
    expect(renderToStaticMarkup(<PassagePanel passages={[]} cited={[]} active={null} answerNumbers={new Set()} onSelect={() => {}} waiting={true} />).includes("Retrieving")).toBe(true);
  });
});

describe("AskForm", () => {
  it("starts with Ask disabled and lists companies", () => {
    const html = renderToStaticMarkup(
      <AskForm companies={[{ ticker: "NWRB", name: "Northwind Robotics, Inc.", fiscal_years: [2025, 2024] }]} busy={false} onSubmit={() => {}} onStop={() => {}} />,
    );
    expect(html.includes("NWRB · Northwind Robotics, Inc.")).toBe(true);
    expect(/<button type="submit" class="primary" disabled/.test(html)).toBe(true);
    expect(html.includes("Try an example")).toBe(true);
  });

  it("offers Stop instead of Ask while an answer is streaming", () => {
    const html = renderToStaticMarkup(<AskForm companies={[]} busy={true} onSubmit={() => {}} onStop={() => {}} />);
    expect(html.includes(">Stop<")).toBe(true);
    expect(html.includes(">Ask<")).toBe(false);
  });
});
