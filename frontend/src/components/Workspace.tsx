import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, companies as fetchCompanies } from "../api";
import { citedPassageNumbers } from "../askState";
import { answerNumberSet } from "../citations";
import type { Company, User } from "../types";
import { useAsk } from "../useAsk";
import { AnswerView } from "./AnswerView";
import { AskForm } from "./AskForm";
import { PassagePanel } from "./PassagePanel";

interface Props {
  token: string;
  user: User;
  onSignOut: () => void;
}

export function Workspace({ token, user, onSignOut }: Props) {
  const [companies, setCompanies] = useState<Company[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const { state, start, stop } = useAsk(token, onSignOut);

  useEffect(() => {
    let cancelled = false;
    fetchCompanies(token)
      .then((list) => !cancelled && setCompanies(list))
      .catch((error) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 401) onSignOut();
        else setLoadError("Could not load the company list. You can still ask questions.");
      });
    return () => {
      cancelled = true;
    };
  }, [token, onSignOut]);

  const cited = citedPassageNumbers(state);
  const answerNumbers = useMemo(() => answerNumberSet(state.text), [state.text]);

  // When an answer finishes, open its first cited passage once; after that the reader is in control.
  const autoOpened = useRef(false);
  const firstCited = cited[0];
  useEffect(() => {
    if (state.status === "loading") {
      autoOpened.current = false;
      setActive(null);
    } else if (state.status === "done" && !autoOpened.current) {
      autoOpened.current = true;
      if (firstCited !== undefined) setActive(firstCited);
    }
  }, [state.status, firstCited]);

  const select = useCallback((n: number) => setActive((current) => (current === n ? null : n)), []);

  return (
    <div className="shell">
      <header className="topbar">
        <strong>Filings Intelligence</strong>
        <span className="muted">
          {user.email}{" "}
          <button className="link" onClick={onSignOut}>
            Sign out
          </button>
        </span>
      </header>
      <main className="layout">
        <section className="column" aria-label="Question and answer">
          <AskForm
            companies={companies}
            busy={state.status === "loading" || state.status === "streaming"}
            onSubmit={start}
            onStop={stop}
          />
          {loadError && <p className="notice">{loadError}</p>}
          <AnswerView state={state} active={active} onCite={select} />
        </section>
        <aside className="column sticky" aria-label="Source passages">
          <PassagePanel
            passages={state.passages}
            cited={cited}
            active={active}
            answerNumbers={answerNumbers}
            onSelect={select}
            waiting={state.status === "loading"}
          />
        </aside>
      </main>
    </div>
  );
}
