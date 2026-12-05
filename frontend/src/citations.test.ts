import { describe, expect, it } from "vitest";
import cases from "./numberCases.json";
import {
  answerNumberSet,
  canonicalNumber,
  citationNumbers,
  highlightPassage,
  numbersIn,
  parseTable,
  splitAnswer,
} from "./citations";

describe("number handling matches the backend verifier", () => {
  for (const c of cases) {
    it(JSON.stringify(c.text.slice(0, 50)), () => {
      expect(numbersIn(c.text)).toEqual(c.numbers);
      expect(numbersIn(c.text).map(canonicalNumber)).toEqual(c.canonical);
      expect(citationNumbers(c.text)).toEqual(c.citations);
    });
  }
});

describe("canonicalNumber", () => {
  it.each([
    ["1,234.50", "1234.5"],
    ["0012", "12"],
    ["391.0", "391"],
    ["100", "100"],
    ["2,025", "2025"],
    ["0.50", "0.5"],
    ["0.00", "0"],
    ["00", "0"],
  ])("%s -> %s", (raw, expected) => {
    expect(canonicalNumber(raw)).toBe(expected);
  });
});

describe("splitAnswer", () => {
  it("makes citation markers and flags only the unsupported numbers", () => {
    const parts = splitAnswer("Sales were $999 billion [1], up 6% [1, 2].", new Set(["999"]));
    expect(parts).toEqual([
      { kind: "text", text: "Sales were $" },
      { kind: "unsupported", text: "999" },
      { kind: "text", text: " billion " },
      { kind: "cite", raw: "[1]", numbers: [1] },
      { kind: "text", text: ", up 6% " },
      { kind: "cite", raw: "[1, 2]", numbers: [1, 2] },
      { kind: "text", text: "." },
    ]);
  });

  it("does not flag list bullets or numbers inside citation markers", () => {
    const parts = splitAnswer("1. Revenue was 5 [1]\n2. Costs were 7 [1]", new Set(["1", "2"]));
    expect(parts.some((p) => p.kind === "unsupported")).toBe(false);
  });

  it("reassembles to the original text", () => {
    const text = "A 5 [1] b 6.5% [2,3] c\n- d 7";
    const parts = splitAnswer(text, new Set(["5", "7"]));
    const rebuilt = parts.map((p) => (p.kind === "cite" ? p.raw : p.text)).join("");
    expect(rebuilt).toBe(text);
  });

  it("returns the whole text as one segment when there is nothing to mark", () => {
    expect(splitAnswer("plain words", new Set())).toEqual([{ kind: "text", text: "plain words" }]);
    expect(splitAnswer("", new Set())).toEqual([]);
  });
});

describe("highlightPassage", () => {
  it("marks numbers that also appear in the answer, ignoring formatting differences", () => {
    const answer = answerNumberSet("Sales were $842.60 million, up 18%.");
    const parts = highlightPassage("Revenue increased 18% to $842.6 million in 2025", answer);
    expect(parts.filter((p) => p.match).map((p) => p.text)).toEqual(["18", "842.6"]);
    expect(parts.map((p) => p.text).join("")).toBe("Revenue increased 18% to $842.6 million in 2025");
  });

  it("returns the text unchanged when the answer has no numbers", () => {
    expect(highlightPassage("abc 12", new Set())).toEqual([{ text: "abc 12", match: false }]);
  });
});

describe("parseTable", () => {
  it("splits a table chunk into caption and rows", () => {
    const t = parseTable({ kind: "table", text: "Table: Revenue by category\n2025 | 2024\nSubscriptions | $312.4 | $238.0" });
    expect(t).toEqual({ caption: "Revenue by category", rows: [["2025", "2024"], ["Subscriptions", "$312.4", "$238.0"]] });
  });
  it("returns null for text chunks and for tables without rows", () => {
    expect(parseTable({ kind: "text", text: "Table: x\na | b" })).toBeNull();
    expect(parseTable({ kind: "table", text: "Table" })).toBeNull();
  });
});
