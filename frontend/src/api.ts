import { decodeEvent, SseParser } from "./sse";
import type { AskEvent, AskFilters, Company, TokenResponse, User } from "./types";

const BASE = (import.meta.env.VITE_API_BASE ?? "/api").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function detailText(body: unknown, fallback: string): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      // FastAPI validation errors: [{loc: [...], msg: "..."}]
      return detail.map((d) => (typeof d === "object" && d && "msg" in d ? String((d as { msg: unknown }).msg) : "")).filter(Boolean).join("; ") || fallback;
    }
  }
  return fallback;
}

async function failure(response: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    /* not JSON */
  }
  const retry = Number.parseInt(response.headers.get("Retry-After") ?? "", 10);
  return new ApiError(detailText(body, `Request failed (${response.status})`), response.status, Number.isFinite(retry) ? retry : null);
}

async function request<T>(path: string, init: RequestInit & { token?: string | null } = {}): Promise<T> {
  const { token, headers, ...rest } = init;
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...rest,
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}), ...headers },
    });
  } catch {
    throw new ApiError("Cannot reach the server. Check your connection.", 0);
  }
  if (!response.ok) throw await failure(response);
  return (await response.json()) as T;
}

export const login = (email: string, password: string) =>
  request<TokenResponse>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });

export const register = (email: string, password: string) =>
  request<TokenResponse>("/auth/register", { method: "POST", body: JSON.stringify({ email, password }) });

export const me = (token: string) => request<User>("/auth/me", { token });

export const companies = (token: string) => request<Company[]>("/companies", { token });

/**
 * Ask a question and report events as they arrive. Resolves when the stream ends; rejects with
 * ApiError for HTTP-level failures (401, 429, 503, ...). Errors inside the stream arrive as an
 * `error` event instead.
 */
export async function ask(
  token: string,
  question: string,
  filters: AskFilters,
  onEvent: (event: AskEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(`${BASE}/ask`, {
      method: "POST",
      signal,
      headers: { "Content-Type": "application/json", Accept: "text/event-stream", Authorization: `Bearer ${token}` },
      body: JSON.stringify({
        question,
        tickers: filters.ticker ? [filters.ticker] : [],
        fiscal_years: filters.fiscalYear ? [filters.fiscalYear] : [],
        sections: [],
        auto_filters: filters.autoFilters,
      }),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Cannot reach the server. Check your connection.", 0);
  }
  if (!response.ok) throw await failure(response);
  if (!response.body) throw new ApiError("The server sent an empty response.", response.status);

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    for (const message of parser.feed(decoder.decode(value, { stream: true }))) {
      const event = decodeEvent(message);
      if (event) onEvent(event);
    }
  }
  for (const message of parser.feed(decoder.decode())) {
    const event = decodeEvent(message);
    if (event) onEvent(event);
  }
}
