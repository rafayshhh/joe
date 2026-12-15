"""Unified multi-provider LLM router for Joe (Gemini, NVIDIA, OpenAI, OpenRouter, Groq, Anthropic, Ollama)."""

from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger(__name__)


NVIDIA_FREE_MODELS: tuple[str, ...] = (
    "meta/llama-3.3-70b-instruct",
    "meta/llama-3.1-8b-instruct",
    "qwen/qwen2.5-72b-instruct",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "deepseek-ai/deepseek-r1-distill-llama-8b",
    "google/gemma-2-9b-it",
)

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-flash-lite-latest",
    "nvidia": NVIDIA_FREE_MODELS[0],
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": "google/gemini-2.0-flash-001",
    "ollama": "llama3.2",
    "openai_compatible": "local-model",
}


def call_provider(
    provider: str,
    model: str,
    system_instruction: str,
    user_prompt: str,
    *,
    temperature: float = 0.65,
    timeout_s: float = 12.0,
    base_url: str = "",
) -> str:
    """Call a non-Gemini LLM provider and return raw text (or empty string on failure)."""
    prov = (provider or "").strip().lower()
    if not prov or prov == "gemini":
        return ""

    if prov == "ollama":
        url = (base_url or os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")).rstrip("/")
        try:
            resp = requests.post(
                f"{url}/api/chat",
                json={
                    "model": model or DEFAULT_MODELS["ollama"],
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": temperature},
                    "messages": [
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=max(5.0, float(timeout_s)),
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    msg = data.get("message")
                    if isinstance(msg, dict):
                        return str(msg.get("content", "") or "")
        except requests.RequestException as exc:
            log.warning("Ollama request failed: %s", type(exc).__name__)
        return ""

    if prov == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            return ""
        try:
            resp = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model or DEFAULT_MODELS["anthropic"],
                    "max_tokens": 1024,
                    "temperature": temperature,
                    "system": system_instruction,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
                timeout=max(5.0, float(timeout_s)),
            )
            if resp.status_code == 200:
                data = resp.json()
                blocks = data.get("content") if isinstance(data, dict) else None
                if isinstance(blocks, list):
                    return "".join(str(b.get("text", "")) for b in blocks if isinstance(b, dict))
        except requests.RequestException as exc:
            log.warning("Anthropic request failed: %s", type(exc).__name__)
        return ""

    # OpenAI-compatible providers: nvidia, openai, openai_compatible, openrouter, groq
    endpoints = {
        "nvidia": ("NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1/chat/completions", DEFAULT_MODELS["nvidia"]),
        "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1/chat/completions", DEFAULT_MODELS["openai"]),
        "openai_compatible": ("OPENAI_API_KEY", (base_url or "http://localhost:1234/v1").rstrip("/") + "/chat/completions", model or "local-model"),
        "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", DEFAULT_MODELS["openrouter"]),
        "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1/chat/completions", DEFAULT_MODELS["groq"]),
    }
    if prov not in endpoints:
        return ""
    env_key, default_url, default_model = endpoints[prov]
    api_key = os.environ.get(env_key, "").strip()
    if not api_key and prov != "openai_compatible":
        return ""
    url = (base_url.rstrip("/") + "/chat/completions") if (base_url and prov != "openai_compatible") else default_url
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    models_to_try: list[str] = []
    if prov == "nvidia":
        for m in (model, *NVIDIA_FREE_MODELS):
            clean_m = (m or "").strip()
            if clean_m and clean_m not in models_to_try:
                models_to_try.append(clean_m)
    else:
        models_to_try.append(model or default_model)

    for candidate_model in models_to_try:
        try:
            resp = requests.post(
                url,
                headers=headers,
                json={
                    "model": candidate_model,
                    "messages": [
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "max_tokens": 1024,
                },
                timeout=max(5.0, float(timeout_s)),
            )
            if resp.status_code != 200:
                log.warning("%s (%s) returned HTTP %s", prov, candidate_model, resp.status_code)
                continue
            data = resp.json()
            choices = data.get("choices") if isinstance(data, dict) else None
            if isinstance(choices, list) and choices:
                first = choices[0]
                if isinstance(first, dict):
                    msg = first.get("message")
                    if isinstance(msg, dict):
                        content = str(msg.get("content", "") or "")
                        if content:
                            return content
        except requests.RequestException as exc:
            log.warning("%s (%s) request failed: %s", prov, candidate_model, type(exc).__name__)
    return ""
