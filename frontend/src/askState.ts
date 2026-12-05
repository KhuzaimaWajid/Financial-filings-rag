/** The state of one question, as a pure reducer so the streaming logic can be tested without a browser. */

import type { AppliedFilters, AskEvent, DoneEvent, Passage, Verification } from "./types";

export type Status = "idle" | "loading" | "streaming" | "done" | "error";

export interface AskState {
  status: Status;
  question: string;
  text: string;
  passages: Passage[];
  notes: string[];
  filters: AppliedFilters | null;
  verification: Verification | null;
  done: DoneEvent | null;
  cached: boolean;
  error: string | null;
}

export const initialState: AskState = {
  status: "idle",
  question: "",
  text: "",
  passages: [],
  notes: [],
  filters: null,
  verification: null,
  done: null,
  cached: false,
  error: null,
};

export type Action =
  | { type: "start"; question: string }
  | { type: "event"; event: AskEvent }
  | { type: "fail"; message: string }
  | { type: "stopped" }
  | { type: "reset" };

export function askReducer(state: AskState, action: Action): AskState {
  switch (action.type) {
    case "reset":
      return initialState;
    case "start":
      return { ...initialState, status: "loading", question: action.question };
    case "fail":
      return { ...state, status: "error", error: action.message };
    case "stopped":
      return state.status === "loading" || state.status === "streaming" ? { ...state, status: "done" } : state;
    case "event":
      return applyEvent(state, action.event);
  }
}

function applyEvent(state: AskState, event: AskEvent): AskState {
  switch (event.event) {
    case "meta":
      return {
        ...state,
        status: "streaming",
        passages: event.data.passages,
        notes: event.data.notes,
        filters: event.data.filters,
        cached: event.data.cached,
      };
    case "token":
      return { ...state, status: "streaming", text: state.text + event.data.text };
    case "replace":
      return { ...state, text: event.data.text };
    case "verification":
      return { ...state, verification: event.data };
    case "done":
      return { ...state, status: "done", done: event.data, cached: event.data.cached || state.cached };
    case "error":
      return { ...state, status: "error", error: event.data.message };
  }
}

/** Passage numbers the answer cites, in the order they first appear. */
export function citedPassageNumbers(state: AskState): number[] {
  return state.done?.citations ?? state.verification?.citations ?? [];
}
