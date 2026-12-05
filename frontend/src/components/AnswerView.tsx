import { useMemo } from "react";
import type { AskState } from "../askState";
import { splitAnswer } from "../citations";
import type { Verification } from "../types";

interface Props {
  state: AskState;
  active: number | null;
  onCite: (n: number) => void;
}

export function AnswerView({ state, active, onCite }: Props) {
  const unsupported = useMemo(() => new Set(state.verification?.unsupported_numbers ?? []), [state.verification]);
  const segments = useMemo(() => splitAnswer(state.text, unsupported), [state.text, unsupported]);
  const known = useMemo(() => new Set(state.passages.map((p) => p.n)), [state.passages]);

  if (state.status === "idle") {
    return (
      <p className="muted hint">
        Answers come only from the filings in the database and cite the passages they use. If the filings do not contain the answer, you will be told so.
      </p>
    );
  }

  const refused = state.done?.refused === true;
  const streaming = state.status === "streaming" || state.status === "loading";

  return (
    <article className="card answer" aria-live="polite" aria-busy={streaming}>
      <h2 className="question">{state.question}</h2>
      {state.notes.map((note) => (
        <p key={note} className="notice">
          {note}
        </p>
      ))}

      {state.status === "loading" && <p className="muted">Searching the filings…</p>}

      {state.text && (
        <p className={refused ? "text refused" : "text"}>
          {segments.map((segment, i) => {
            if (segment.kind === "text") return <span key={i}>{segment.text}</span>;
            if (segment.kind === "unsupported") {
              return (
                <mark key={i} className="unsupported" title="This number was not found in the cited passages">
                  {segment.text}
                </mark>
              );
            }
            return (
              <span key={i} className="cites">
                {segment.numbers.map((n) => (
                  <button
                    key={n}
                    type="button"
                    className={`cite${active === n ? " on" : ""}`}
                    disabled={!known.has(n)}
                    aria-pressed={active === n}
                    aria-label={known.has(n) ? `Show source passage ${n}` : `Passage ${n} does not exist`}
                    onClick={() => onCite(n)}
                  >
                    {n}
                  </button>
                ))}
              </span>
            );
          })}
          {state.status === "streaming" && <span className="caret" aria-hidden="true" />}
        </p>
      )}

      {refused && <p className="muted">No passage in the ingested filings answers this. Try naming the company and fiscal year.</p>}
      {state.verification && !refused && <VerificationBanner v={state.verification} />}

      {state.error && (
        <p role="alert" className="error">
          {state.error}
        </p>
      )}

      {state.done && (
        <p className="meta">
          {state.cached ? "Cached answer · " : ""}
          {(state.done.latency_ms / 1000).toFixed(1)} s
          {state.done.tokens_used > 0 ? ` · ${state.done.tokens_used} tokens` : ""}
          {state.filters && state.filters.tickers.length > 0
            ? ` · searched ${state.filters.tickers.join(", ")}${state.filters.fiscal_years.length ? ` FY${state.filters.fiscal_years.join(", FY")}` : ""}`
            : ""}
        </p>
      )}
    </article>
  );
}

export function VerificationBanner({ v }: { v: Verification }) {
  if (v.passed) {
    return (
      <p className="banner ok">
        Checked: every citation exists{v.checked_numbers > 0 ? ` and all ${v.checked_numbers} numbers appear in the cited passages` : ""}.
      </p>
    );
  }
  const problems: string[] = [];
  if (!v.has_citations) problems.push("The answer cites no passage.");
  if (v.invalid_citations.length) problems.push(`It cites passages that do not exist: ${v.invalid_citations.join(", ")}.`);
  if (v.unsupported_numbers.length) {
    problems.push(`These numbers were not found in the cited passages: ${v.unsupported_numbers.join(", ")}. They are highlighted above.`);
  }
  return (
    <div className="banner warn" role="status">
      <strong>Could not fully verify this answer.</strong>
      <ul>
        {problems.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
      <span className="muted">Check the source passages before relying on it.</span>
    </div>
  );
}
