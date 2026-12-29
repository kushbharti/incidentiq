"""Unified OpenRouter LLM client factory (access any model/provider via one API)."""

from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from incidentiq.core.config import Settings
from incidentiq.core.exceptions import ConfigurationError

TModel = TypeVar("TModel", bound=BaseModel)


class StructuredLLMClient(Protocol):
    """Minimal async structured-output interface consumed by agent nodes."""

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> tuple[TModel, int]:
        """Return (validated_pydantic_output, estimated_tokens_used)."""
        ...


class OpenRouterStructuredClient:
    """Adapter over LangChain ChatOpenAI configured exclusively for OpenRouter."""

    def __init__(self, chat_model: object, *, model_name: str) -> None:
        self._chat_model = chat_model
        self.model_name = model_name

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
    ) -> tuple[TModel, int]:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._chat_model.with_structured_output(  # type: ignore[attr-defined]
            response_model,
            method="function_calling",
        )
        result = await runnable.ainvoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        if not isinstance(result, response_model):
            raise ValueError(
                f"OpenRouter model '{self.model_name}' returned invalid structured output."
            )
        # Conservative char-based fallback estimate when provider omits token metadata.
        est_tokens = max(
            1, (len(system_prompt) + len(user_prompt) + len(result.model_dump_json())) // 4
        )
        return result, est_tokens


def create_llm_client(settings: Settings) -> StructuredLLMClient:
    """Build a structured LLM client backed by OpenRouter."""
    if settings.openrouter_api_key is None:
        raise ConfigurationError("OPENROUTER_API_KEY is required to run investigations.")

    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(
        model=settings.openrouter_model,
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        temperature=settings.llm_temperature,
        max_completion_tokens=settings.llm_max_tokens,
        timeout=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        default_headers={
            "HTTP-Referer": settings.openrouter_site_url,
            "X-Title": settings.openrouter_app_name,
        },
    )
    return OpenRouterStructuredClient(model, model_name=settings.openrouter_model)
