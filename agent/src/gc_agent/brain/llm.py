"""Provider-agnostic LLM interface (ADR-0002).

All LLM calls go through an ``LLMClient`` so they can be logged (llm_calls table),
mocked in tests and swapped between providers. Default implementation: OpenAI.
"""

from typing import Protocol


class LLMClient(Protocol):
    def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        """Return the model's text (or JSON string when ``json_schema`` is given)."""
        ...


# TODO: OpenAIClient(LLMClient) using settings.openai_model; log every call to the store.
