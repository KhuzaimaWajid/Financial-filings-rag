import { useCallback, useEffect, useReducer, useRef } from "react";
import { ApiError, ask } from "./api";
import { askReducer, initialState } from "./askState";
import type { AskFilters } from "./types";

/** Runs one question at a time. A new question cancels the one in flight. */
export function useAsk(token: string, onUnauthorized: () => void) {
  const [state, dispatch] = useReducer(askReducer, initialState);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => () => controller.current?.abort(), []);

  const start = useCallback(
    async (question: string, filters: AskFilters) => {
      controller.current?.abort();
      const mine = new AbortController();
      controller.current = mine;
      dispatch({ type: "start", question });
      try {
        await ask(token, question, filters, (event) => {
          if (!mine.signal.aborted) dispatch({ type: "event", event });
        }, mine.signal);
      } catch (error) {
        if (mine.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized();
          return;
        }
        const wait = error instanceof ApiError && error.retryAfter ? ` Try again in ${formatWait(error.retryAfter)}.` : "";
        dispatch({ type: "fail", message: (error instanceof Error ? error.message : "Something went wrong.") + (error instanceof ApiError && error.status === 429 ? wait : "") });
      }
    },
    [token, onUnauthorized],
  );

  const stop = useCallback(() => {
    controller.current?.abort();
    dispatch({ type: "stopped" });
  }, []);

  return { state, start, stop };
}

export function formatWait(seconds: number): string {
  if (seconds < 90) return `${seconds} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${Math.round(seconds / 3600)} h`;
}
