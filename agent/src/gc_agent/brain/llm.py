"""Provider-agnostic LLM interface (ADR-0002).

All LLM calls go through an ``LLMClient`` so they can be logged (llm_calls table),
mocked in tests and swapped between providers. Default implementation: OpenAI.
"""

from typing import Protocol


class LLMClient(Protocol):
    def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        """Return the model's text (or JSON string when ``json_schema`` is given)."""
        ...


# TODO: OpenAIClient(LLMClient) using settings.openai_model and settings.openai_base_url
# (pass base_url=... or None to openai.OpenAI, so OpenRouter works unchanged);
# log every call to the store.
