"""Hold back the first few streamed characters until we know the model is not refusing.

The model answers `NOT_FOUND` (and nothing else) when the passages lack the answer. If we
streamed tokens straight to the browser the user would briefly see "NOT_F..." flash by.
The gate buffers until the text either diverges from "NOT_FOUND" (release it) or completes
it (swallow everything; the caller shows a proper message instead).
"""

from __future__ import annotations

from app.answer.prompt import NOT_FOUND


class RefusalGate:
    def __init__(self) -> None:
        self._buffer = ""
        self._decided = False
        self._refusal = False

    @property
    def is_refusal(self) -> bool:
        return self._decided and self._refusal

    def feed(self, chunk: str) -> str:
        """Return the text that is safe to show now (possibly empty)."""
        if self._decided:
            return "" if self._refusal else chunk
        self._buffer += chunk
        probe = self._buffer.lstrip()
        if not probe:
            return ""
        if NOT_FOUND.startswith(probe):
            if len(probe) == len(NOT_FOUND):
                self._decided, self._refusal = True, True
                self._buffer = ""
            return ""
        if probe.startswith(NOT_FOUND):
            self._decided, self._refusal = True, True
            self._buffer = ""
            return ""
        self._decided = True
        released, self._buffer = self._buffer, ""
        return released

    def finish(self) -> str:
        """End of stream: release anything still held (a short answer that never decided)."""
        if self._decided:
            return ""
        self._decided = True
        released, self._buffer = self._buffer, ""
        return released
