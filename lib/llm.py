"""LLM client factory. OpenAI-compatible for both Chutes and OpenRouter."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Disable kalibr auto-setup so we can redirect the file exporter to logs/
os.environ.setdefault("KALIBR_AUTO_INSTRUMENT", "false")

import kalibr  # noqa: E402
from kalibr.collector import FileSpanExporter, setup_collector  # noqa: E402
from kalibr.instrumentation import auto_instrument  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402

# ── Kalibr: manual setup with logs/ file path ────────────────────────────────

_LOG_DIR = Path(__file__).parent.parent / "logs"
_LOG_DIR.mkdir(exist_ok=True)

_provider = setup_collector(
    service_name=os.getenv("KALIBR_SERVICE_NAME", "kalibr"),
    file_export=False,  # skip the hardcoded /tmp path
    console_export=os.getenv("KALIBR_CONSOLE_EXPORT", "false").lower() == "true",
)

from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: E402

_provider.add_span_processor(
    BatchSpanProcessor(FileSpanExporter(str(_LOG_DIR / "kalibr_spans.jsonl")))
)

auto_instrument(["openai", "anthropic", "google"])

# ── Client singletons ────────────────────────────────────────────────────────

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
