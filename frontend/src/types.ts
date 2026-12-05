/** Shapes of what the backend sends. They mirror backend/app/answer/pipeline.py and api/schemas.py. */

export interface Passage {
  n: number;
  chunk_id: number;
  ticker: string;
  company: string;
  fiscal_year: number;
  form_type: string;
  section: string;
  kind: string; // "text" | "table"
  text: string;
  url: string;
}

export interface AppliedFilters {
  tickers: string[];
  fiscal_years: number[];
  sections: string[];
}

export interface MetaEvent {
  filters: AppliedFilters;
  notes: string[];
  passages: Passage[];
  cached: boolean;
}

export interface Verification {
  passed: boolean;
  citations: number[];
  invalid_citations: number[];
  has_citations: boolean;
  unsupported_numbers: string[];
  checked_numbers: number;
  mode?: string;
}

export interface DoneEvent {
  query_id: number | null;
  refused: boolean;
  cached: boolean;
  tokens_used: number;
  latency_ms: number;
  cited_chunk_ids: number[];
  citations: number[];
}

export type AskEvent =
  | { event: "meta"; data: MetaEvent }
  | { event: "token"; data: { text: string } }
  | { event: "replace"; data: { text: string } }
  | { event: "verification"; data: Verification }
  | { event: "done"; data: DoneEvent }
  | { event: "error"; data: { message: string } };

export interface User {
  id: number;
  email: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface Company {
  ticker: string;
  name: string;
  fiscal_years: number[];
}

export interface AskFilters {
  ticker: string; // "" = any
  fiscalYear: number | null; // null = any
  autoFilters: boolean;
}
