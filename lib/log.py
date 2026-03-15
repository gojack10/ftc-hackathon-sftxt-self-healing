"""Shared file logger for harness events — works in both CLI and TUI mode.

Writes timestamped plaintext to logs/harness.log so it can be tailed or read
by an external agent (e.g. Claude) to steer the run.
"""

import json
import logging
from pathlib import Path

_LOG_DIR = Path(__file__).parent.parent / "logs"
_LOG_FILE = _LOG_DIR / "harness.log"

_logger: logging.Logger | None = None


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger

    _LOG_DIR.mkdir(exist_ok=True)

    _logger = logging.getLogger("harness")
    _logger.setLevel(logging.DEBUG)
    _logger.propagate = False

    handler = logging.FileHandler(_LOG_FILE, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))
    _logger.addHandler(handler)

    return _logger


def log_event(source: str, event: str, data: dict) -> None:
    """Log a structured harness event to the log file.

    Args:
        source: "overseer", "probe", or "harness"
        event: event type (tool_call, tool_result, phase, tokens, etc.)
        data: event payload
    """
    logger = _get_logger()

    match event:
        case "tool_call":
            args = _compact_args(data.get("args", {}))
            logger.info("[%s] → %s(%s)", source, data["name"], args)
        case "tool_result":
            name = data.get("name", "")
            result = data.get("result", "")[:200].replace("\n", " ")
            logger.info("[%s] ← %s: %s", source, name, result)
        case "tokens":
            reasoning = data.get("reasoning_tokens")
            suffix = f", {reasoning}r" if reasoning else ""
            logger.info(
                "[%s] tokens: %s total (%sp + %sc%s)",
                source,
                data.get("total_tokens"),
                data.get("prompt_tokens"),
                data.get("completion_tokens"),
                suffix,
            )
        case "phase":
            logger.info("[%s] ── %s ──", source, data.get("phase", "").upper())
        case "briefing":
            content = data.get("content", "")[:400].replace("\n", " | ")
            logger.info("[%s] briefing: %s", source, content)
        case "reasoning":
            content = data.get("content", "")
            if content:
                logger.info("[%s] reasoning: %s", source, content[:200].replace("\n", " "))
        case "assistant":
            content = data.get("content", "")
            if content:
                logger.info("[%s] assistant: %s", source, content[:200].replace("\n", " "))
        case "terminal":
            logger.info("[%s] TERMINAL: %s", source, data.get("event_type"))
        case "done":
            nid = data.get("probe_node_id") or "unknown"
            logger.info("[%s] done → node %s", source, nid[:8])
        case _:
            logger.info("[%s] %s: %s", source, event, json.dumps(data, default=str)[:200])


def log_info(source: str, message: str) -> None:
    """Log a freeform info message."""
    _get_logger().info("[%s] %s", source, message)


def _compact_args(args: dict) -> str:
    parts = []
    for k, v in args.items():
        s = str(v)
        if len(s) > 60:
            s = s[:57] + "…"
        parts.append(f"{k}={s}")
    return ", ".join(parts)
