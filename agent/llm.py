"""OpenAI-compatible LLM client (OpenRouter / vLLM) with JSON parsing & fallbacks."""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI

from agent.state import AdjudicationOutput
from db.config import Settings, get_settings


_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def extract_json_object(text: str) -> Dict[str, Any]:
    """Extract and parse a JSON object from raw LLM output (handles markdown fences)."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = _JSON_BLOCK_RE.search(cleaned)
    if match:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"Could not extract valid JSON object from LLM response: {text[:240]}")


class LLMClient:
    """Thin wrapper over any OpenAI-compatible endpoint with automatic free-model fallback."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.client = OpenAI(
            api_key=self.settings.openrouter_api_key,
            base_url=self.settings.openrouter_base_url,
            default_headers={
                "HTTP-Referer": "https://github.com/AgastyaValisetty/fraudgraph",
                "X-Title": "FraudGraph",
            },
            timeout=45.0,
        )
        self.models: List[str] = [self.settings.llm_model] + [
            m for m in self.settings.llm_fallback_models if m != self.settings.llm_model
        ]

    def generate_adjudication(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 1600,
    ) -> Tuple[AdjudicationOutput, int, int, str]:
        """Call LLM and validate output against AdjudicationOutput Pydantic schema.

        Returns (parsed_output, prompt_tokens, completion_tokens, model_used).
        """
        last_err: Optional[Exception] = None
        for model in self.models:
            for attempt in range(2):
                try:
                    kwargs: Dict[str, Any] = {
                        "model": model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    }
                    # Prefer non-reasoning fast JSON output when supported by OpenRouter providers
                    if "nemotron" in model or "glm" in model or "gemma" in model:
                        kwargs["extra_body"] = {"reasoning": {"effort": "none"}}
                    try:
                        resp = self.client.chat.completions.create(**kwargs)
                    except Exception:
                        # Retry without extra_body if provider rejects reasoning param
                        kwargs.pop("extra_body", None)
                        resp = self.client.chat.completions.create(**kwargs)

                    msg = resp.choices[0].message
                    content = msg.content or ""
                    if not content.strip():
                        # Some reasoning models place the final answer in reasoning field
                        content = getattr(msg, "reasoning", None) or getattr(msg, "reasoning_content", None) or ""
                    # Some reasoning models return JSON after thinking tags
                    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
                    data = extract_json_object(content)
                    # Normalize verdict casing & list fields
                    if "verdict" in data and isinstance(data["verdict"], str):
                        data["verdict"] = data["verdict"].strip().upper()
                    parsed = AdjudicationOutput.model_validate(data)
                    usage = getattr(resp, "usage", None)
                    p_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
                    c_tok = int(getattr(usage, "completion_tokens", 0) or 0)
                    return parsed, p_tok, c_tok, model
                except Exception as exc:
                    last_err = exc
                    msg_str = str(exc).lower()
                    if "429" in msg_str or "rate" in msg_str:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    # Move to next fallback model on invalid response/provider error
                    break
        raise RuntimeError(f"All LLM models failed. Last error: {last_err}")
