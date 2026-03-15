"""LLM client factory. Reads models.toml for endpoint/model configuration."""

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

from lib.config import RoleConfig, load_models_config  # noqa: E402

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

# ── Config-driven clients ─────────────────────────────────────────────────────

_roles: dict[str, RoleConfig] | None = None
_clients: dict[str, AsyncOpenAI] = {}


def _ensure_loaded() -> dict[str, RoleConfig]:
    global _roles
    if _roles is None:
        _roles = load_models_config()
    return _roles


def get_client(role: str) -> AsyncOpenAI:
    """Get or create the AsyncOpenAI client for a pipeline role."""
    if role not in _clients:
        roles = _ensure_loaded()
        rc = roles.get(role)
        if not rc:
            raise SystemExit(f"Error: no pipeline role '{role}' in models.toml")
        _clients[role] = AsyncOpenAI(api_key=rc.api_key, base_url=rc.url)
    return _clients[role]


def get_model(role: str) -> str:
    """Get the model string for a pipeline role."""
    roles = _ensure_loaded()
    rc = roles.get(role)
    if not rc:
        raise SystemExit(f"Error: no pipeline role '{role}' in models.toml")
    return rc.model
