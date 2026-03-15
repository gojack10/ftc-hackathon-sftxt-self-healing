"""LLM client factory. OpenAI-compatible for both Chutes and OpenRouter."""

import os

from dotenv import load_dotenv

load_dotenv()

import kalibr  # noqa: F401,E402 — auto-patches openai for tracing
from openai import AsyncOpenAI

CHUTES_BASE_URL = "https://llm.chutes.ai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

_chutes_client: AsyncOpenAI | None = None
_openrouter_client: AsyncOpenAI | None = None


def get_chutes_client() -> AsyncOpenAI:
    """Get or create the shared Chutes client."""
    global _chutes_client
    if _chutes_client is None:
        api_key = os.environ.get("CHUTES_API_KEY")
        if not api_key:
            raise SystemExit("Error: Set CHUTES_API_KEY environment variable")
        _chutes_client = AsyncOpenAI(api_key=api_key, base_url=CHUTES_BASE_URL)
    return _chutes_client


def get_openrouter_client() -> AsyncOpenAI:
    """Get or create the shared OpenRouter client."""
    global _openrouter_client
    if _openrouter_client is None:
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            raise SystemExit("Error: Set OPENROUTER_API_KEY environment variable")
        _openrouter_client = AsyncOpenAI(api_key=api_key, base_url=OPENROUTER_BASE_URL)
    return _openrouter_client
