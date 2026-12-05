import { useMemo, useState, type FormEvent, type KeyboardEvent } from "react";
import type { AskFilters, Company } from "../types";

interface Props {
  companies: Company[];
  busy: boolean;
  onSubmit: (question: string, filters: AskFilters) => void;
  onStop: () => void;
}

export function AskForm({ companies, busy, onSubmit, onStop }: Props) {
  const [question, setQuestion] = useState("");
  const [ticker, setTicker] = useState("");
  const [fiscalYear, setFiscalYear] = useState<number | null>(null);
  const [autoFilters, setAutoFilters] = useState(true);

  const years = useMemo(() => companies.find((c) => c.ticker === ticker)?.fiscal_years ?? [], [companies, ticker]);
  const example = companies[0];
  const trimmed = question.trim();
  const tooShort = trimmed.length < 3;

  function submit(event?: FormEvent) {
    event?.preventDefault();
    if (busy || tooShort) return;
    onSubmit(trimmed, { ticker, fiscalYear, autoFilters });
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) submit();
  }

  return (
    <form className="card" onSubmit={submit}>
      <label htmlFor="question" className="sr-only">
        Your question
      </label>
      <textarea
        id="question"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={onKeyDown}
        placeholder="Ask about a company's 10-K, e.g. what are its main supply risks?"
        rows={3}
        maxLength={500}
      />
      <div className="row">
        <label>
          Company
          <select
            value={ticker}
            onChange={(e) => {
              setTicker(e.target.value);
              setFiscalYear(null);
            }}
          >
            <option value="">Any</option>
            {companies.map((c) => (
              <option key={c.ticker} value={c.ticker}>
                {c.ticker} · {c.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Fiscal year
          <select
            value={fiscalYear ?? ""}
            onChange={(e) => setFiscalYear(e.target.value ? Number(e.target.value) : null)}
            disabled={years.length === 0}
          >
            <option value="">Any</option>
            {years.map((y) => (
              <option key={y} value={y}>
                {y}
              </option>
            ))}
          </select>
        </label>
        <label className="check">
          <input type="checkbox" checked={autoFilters} onChange={(e) => setAutoFilters(e.target.checked)} />
          Detect company and year in my question
        </label>
      </div>
      <div className="row end">
        {example && !question && (
          <button
            type="button"
            className="link"
            onClick={() => setQuestion(`What were ${example.name}'s revenue and net income in fiscal ${example.fiscal_years[0] ?? ""}?`)}
          >
            Try an example
          </button>
        )}
        <span className="grow" />
        {busy ? (
          <button type="button" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button type="submit" className="primary" disabled={tooShort}>
            Ask
          </button>
        )}
      </div>
    </form>
  );
}
