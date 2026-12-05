import { useEffect, useRef } from "react";
import { highlightPassage, parseTable } from "../citations";
import type { Passage } from "../types";

interface Props {
  passages: Passage[];
  cited: number[];
  active: number | null;
  answerNumbers: ReadonlySet<string>;
  onSelect: (n: number) => void;
  waiting: boolean;
}

export function PassagePanel({ passages, cited, active, answerNumbers, onSelect, waiting }: Props) {
  if (passages.length === 0) {
    return (
      <div className="card">
        <h2>Source passages</h2>
        <p className="muted">{waiting ? "Retrieving…" : "The passages an answer is based on appear here. Click a citation number to jump to its passage."}</p>
      </div>
    );
  }
  return (
    <div className="stack">
      <h2>Source passages</h2>
      {passages.map((p) => (
        <PassageCard
          key={p.chunk_id}
          passage={p}
          isCited={cited.includes(p.n)}
          isActive={active === p.n}
          answerNumbers={answerNumbers}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}

interface CardProps {
  passage: Passage;
  isCited: boolean;
  isActive: boolean;
  answerNumbers: ReadonlySet<string>;
  onSelect: (n: number) => void;
}

function PassageCard({ passage, isCited, isActive, answerNumbers, onSelect }: CardProps) {
  const ref = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (isActive) ref.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [isActive]);

  const table = parseTable(passage);
  const link = /^https?:\/\//.test(passage.url) ? passage.url : null;
  return (
    <article ref={ref} className={`card passage${isActive ? " active" : ""}${isCited ? "" : " uncited"}`} id={`passage-${passage.n}`}>
      <header>
        <button type="button" className={`cite${isActive ? " on" : ""}`} aria-pressed={isActive} onClick={() => onSelect(passage.n)} aria-label={`Passage ${passage.n}`}>
          {passage.n}
        </button>
        <div className="grow">
          <strong>
            {passage.ticker} · FY{passage.fiscal_year} {passage.form_type}
          </strong>
          <div className="muted small">
            {passage.section}
            {passage.kind === "table" ? " · table" : ""}
            {isCited ? "" : " · not cited"}
          </div>
        </div>
        {link && (
          <a href={link} target="_blank" rel="noreferrer noopener" className="small">
            SEC.gov ↗
          </a>
        )}
      </header>
      {table ? (
        <div className="table-wrap">
          <table>
            <caption>{table.caption}</caption>
            <tbody>
              {table.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => {
                    const Cell = r === 0 || c === 0 ? "th" : "td";
                    return (
                      <Cell key={c} scope={r === 0 ? "col" : c === 0 ? "row" : undefined}>
                        <Highlighted text={cell} numbers={answerNumbers} />
                      </Cell>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        passage.text.split(/\n{2,}/).map((paragraph, i) => (
          <p key={i} className="passage-text">
            <Highlighted text={paragraph} numbers={answerNumbers} />
          </p>
        ))
      )}
    </article>
  );
}

function Highlighted({ text, numbers }: { text: string; numbers: ReadonlySet<string> }) {
  return (
    <>
      {highlightPassage(text, numbers).map((part, i) =>
        part.match ? (
          <mark key={i} className="hit">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}
