"""Shared constants and utilities."""

import os
import re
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


def load_prompt(name: str) -> str:
    """Load a prompt file from the prompts/ directory.

    Args:
        name: Prompt filename without extension (e.g., "overseer")

    Returns the prompt text, or raises FileNotFoundError.
    """
    path = Path(__file__).parent.parent / "prompts" / f"{name}.txt"
    return path.read_text()
