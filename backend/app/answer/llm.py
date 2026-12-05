"""LLM access behind a tiny interface, so the answer pipeline can be tested with a scripted model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, AsyncIterator, Protocol, Union


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


LLMEvent = Union[TextDelta, Usage]


class LLMClient(Protocol):
    model: str

    def stream(self, system: str, user: str, max_tokens: int) -> AsyncIterator[LLMEvent]:
        """Yield TextDelta pieces as they arrive, then one Usage event at the end."""


class AnthropicLLM:
    """Streams a completion from the Anthropic Messages API."""

    def __init__(self, api_key: str, model: str):
        from anthropic import AsyncAnthropic  # imported here so tests and tools need not have the SDK

        self.model = model
        self._client: Any = AsyncAnthropic(api_key=api_key)

    async def stream(self, system: str, user: str, max_tokens: int) -> AsyncIterator[LLMEvent]:
        async with self._client.messages.stream(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        ) as stream:
            async for piece in stream.text_stream:
                yield TextDelta(piece)
            final = await stream.get_final_message()
        yield Usage(int(final.usage.input_tokens), int(final.usage.output_tokens))
