/**
 * Turn answer text into renderable pieces: plain text, clickable citation markers, and numbers
 * the backend verifier could not find in the cited passages. Number handling mirrors
 * backend/app/answer/verifier.py so the UI flags exactly what the server flagged.
 */

import type { Passage } from "./types";

export type Segment =
  | { kind: "text"; text: string }
  | { kind: "cite"; raw: string; numbers: number[] }
  | { kind: "unsupported"; text: string };

export interface PassageSegment {
  text: string;
  match: boolean;
}

const CITATION = String.raw`\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]`;
const NUMBER = String.raw`(?<![\w.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\w)`;
const LIST_MARKER = /^[ \t]*(?:\d{1,2}[.)]|[-*•])[ \t]+/gm;

/** "1,234.50" -> "1234.5", "0012" -> "12": equal values give equal strings (string maths, no floats). */
export function canonicalNumber(raw: string): string {
  const cleaned = raw.replace(/,/g, "");
  const [intPart = "", fracPart = ""] = cleaned.split(".");
  const integer = intPart.replace(/^0+(?=\d)/, "") || "0";
  const fraction = fracPart.replace(/0+$/, "");
  return fraction ? `${integer}.${fraction}` : integer;
}

function listMarkerSpans(text: string): Array<[number, number]> {
  return Array.from(text.matchAll(LIST_MARKER), (m) => [m.index ?? 0, (m.index ?? 0) + m[0].length]);
}

function inside(spans: Array<[number, number]>, start: number, end: number): boolean {
  return spans.some(([s, e]) => start >= s && end <= e);
}

/** Citation numbers in order of first appearance: "[2][1, 3][2]" -> [2, 1, 3]. */
export function citationNumbers(text: string): number[] {
  const seen: number[] = [];
  for (const m of text.matchAll(new RegExp(CITATION, "g"))) {
    for (const part of (m[1] ?? "").split(",")) {
      const n = Number.parseInt(part, 10);
      if (!seen.includes(n)) seen.push(n);
    }
  }
  return seen;
}

/** Every number in `text` that is not a citation marker or a list bullet, as written. */
export function numbersIn(text: string): string[] {
  const markers = listMarkerSpans(text);
  const found: string[] = [];
  for (const m of text.matchAll(new RegExp(`${CITATION}|(${NUMBER})`, "g"))) {
    if (m[2] === undefined) continue; // a citation marker
    const start = m.index ?? 0;
    if (!inside(markers, start, start + m[0].length)) found.push(m[2]);
  }
  return found;
}

export function splitAnswer(text: string, unsupported: ReadonlySet<string>): Segment[] {
  const markers = listMarkerSpans(text);
  const segments: Segment[] = [];
  let last = 0;
  const push = (end: number) => {
    if (end > last) segments.push({ kind: "text", text: text.slice(last, end) });
  };
  for (const m of text.matchAll(new RegExp(`${CITATION}|(${NUMBER})`, "g"))) {
    const start = m.index ?? 0;
    const end = start + m[0].length;
    if (m[2] === undefined) {
      push(start);
      const numbers = (m[1] ?? "").split(",").map((p) => Number.parseInt(p, 10));
      segments.push({ kind: "cite", raw: m[0], numbers });
      last = end;
    } else if (unsupported.has(m[2]) && !inside(markers, start, end)) {
      push(start);
      segments.push({ kind: "unsupported", text: m[2] });
      last = end;
    }
  }
  push(text.length);
  return segments;
}

/** Split a passage so numbers that also appear in the answer can be highlighted. */
export function highlightPassage(text: string, answerNumbers: ReadonlySet<string>): PassageSegment[] {
  if (answerNumbers.size === 0) return [{ text, match: false }];
  const out: PassageSegment[] = [];
  let last = 0;
  for (const m of text.matchAll(new RegExp(NUMBER, "g"))) {
    const start = m.index ?? 0;
    if (!answerNumbers.has(canonicalNumber(m[0]))) continue;
    if (start > last) out.push({ text: text.slice(last, start), match: false });
    out.push({ text: m[0], match: true });
    last = start + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), match: false });
  return out.length > 0 ? out : [{ text, match: false }];
}

/** Canonical form of every number in the answer, used to highlight the same figures in passages. */
export function answerNumberSet(answer: string): Set<string> {
  return new Set(numbersIn(answer).map(canonicalNumber));
}

export interface ParsedTable {
  caption: string;
  rows: string[][];
}

/** Chunks of kind "table" look like "Table: caption\nrow | cell | cell". */
export function parseTable(passage: Pick<Passage, "kind" | "text">): ParsedTable | null {
  if (passage.kind !== "table") return null;
  const lines = passage.text.split("\n").filter((l) => l.trim() !== "");
  const first = lines[0];
  if (first === undefined || !first.startsWith("Table")) return null;
  const caption = first.replace(/^Table:?\s*/, "");
  const rows = lines.slice(1).map((l) => l.split(" | ").map((c) => c.trim()));
  return rows.length > 0 ? { caption, rows } : null;
}
