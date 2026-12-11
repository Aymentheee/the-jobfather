"""Thin, model-agnostic LLM wrapper built on litellm.

The model and credentials are driven entirely by ``.env`` so you can swap
Gemini / DeepSeek / OpenRouter / OpenAI without touching code.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from dotenv import load_dotenv

load_dotenv()

# Keep litellm quiet: it prints a multi-line "Provider List / Give Feedback"
# banner and deprecation warnings on every handled error, which floods bulk runs.
logging.getLogger("LiteLLM").setLevel(logging.ERROR)


class LLMClient:
    def __init__(
        self,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self.model = model or os.getenv("LLM_MODEL", "gemini/gemini-flash-lite-latest")
        self.temperature = (
            temperature if temperature is not None
            else float(os.getenv("LLM_TEMPERATURE", "0.2"))
        )
        self.max_tokens = (
            max_tokens if max_tokens is not None
            else int(os.getenv("LLM_MAX_TOKENS", "4096"))
        )

    def complete(self, system: str, user: str, json_mode: bool = False) -> str:
        """Return the raw text completion. Imports litellm lazily."""
        import litellm  # heavy import kept out of module load

        # Newer models reject params like `temperature`; let litellm drop
        # whatever a given model doesn't support instead of erroring out.
        litellm.drop_params = True
        litellm.suppress_debug_info = True  # silence the error banners on handled failures

        kwargs: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "num_retries": 3,  # ride out transient 429/503/timeout from the provider
        }
        if json_mode:
            # Best-effort: many providers honour this; we still parse defensively.
            kwargs["response_format"] = {"type": "json_object"}
        # Non-streaming call: litellm returns a ModelResponse (its stubs also allow
        # stream/async wrappers, which this client never requests).
        resp: Any = litellm.completion(**kwargs)
        return resp["choices"][0]["message"]["content"] or ""

    def complete_json(self, system: str, user: str) -> dict:
        """Return a parsed JSON object, tolerating fences/prose around it."""
        raw = self.complete(system, user, json_mode=True)
        return _extract_json(raw)


def _extract_json(text: str) -> dict:
    """Parse the first JSON object found in ``text`` (handles ```json fences)."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise
