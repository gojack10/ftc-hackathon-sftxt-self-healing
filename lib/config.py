"""Shared constants and utilities."""

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console

load_dotenv()

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

console = Console()

PUMPKIN_DIR = Path.home() / "Pumpkin"

SIFTTEXT_ENDPOINT = "https://app.sifttext.com/mcp"

# Set after bug tree is created on SiftText
BUG_TREE_ID: str | None = os.environ.get("BUG_TREE_ID")
BUG_ROOT_NODE_ID: str | None = os.environ.get("BUG_ROOT_NODE_ID")


_MODELS_TOML = Path(__file__).parent.parent / "models.toml"


@dataclass(frozen=True)
class RoleConfig:
    """Resolved configuration for a pipeline role (overseer/probe)."""
    url: str
    api_key: str
    model: str


def load_models_config() -> dict[str, RoleConfig]:
    """Load models.toml and resolve each pipeline role to a RoleConfig.

    Returns a dict keyed by role name (e.g. "overseer", "probe").
    """
    if not _MODELS_TOML.exists():
        raise SystemExit(
            f"Error: {_MODELS_TOML} not found. "
            f"Copy models.toml.example to models.toml and configure it."
        )

    with open(_MODELS_TOML, "rb") as f:
        cfg = tomllib.load(f)

    endpoints = cfg.get("endpoints", {})
    profiles = cfg.get("profiles", {})
    pipeline = cfg.get("pipeline", {})

    resolved: dict[str, RoleConfig] = {}
    for role, profile_name in pipeline.items():
        profile = profiles.get(profile_name)
        if not profile:
            raise SystemExit(
                f"Error: pipeline.{role} references unknown profile '{profile_name}'"
            )
        ep_name = profile["endpoint"]
        ep = endpoints.get(ep_name)
        if not ep:
            raise SystemExit(
                f"Error: profile '{profile_name}' references unknown endpoint '{ep_name}'"
            )
        api_key = os.environ.get(ep["api_key_env"], "")
        if not api_key:
            raise SystemExit(
                f"Error: Set {ep['api_key_env']} environment variable "
                f"(needed by endpoint '{ep_name}')"
            )
        resolved[role] = RoleConfig(
            url=ep["url"],
            api_key=api_key,
            model=profile["model"],
        )

    return resolved


def load_prompt(name: str) -> str:
    """Load a prompt file from the prompts/ directory.

    Args:
        name: Prompt filename without extension (e.g., "overseer")

    Returns the prompt text, or raises FileNotFoundError.
    """
    path = Path(__file__).parent.parent / "prompts" / f"{name}.txt"
    return path.read_text()
