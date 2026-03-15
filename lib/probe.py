"""Probe agent — two-phase single-chat: work then document."""

import asyncio
import json
from json_repair import repair_json
from dataclasses import dataclass, field
from collections.abc import Callable, Awaitable

from openai import AsyncOpenAI, BadRequestError

from lib.config import load_prompt
from lib.dispatch import execute_codebase_tool, execute_documentation_tool
from lib.sifttext import SiftTextClient
from lib.tools import CODEBASE_TOOLS, DOCUMENTATION_TOOLS

DOC_MAX_TURNS = 10


@dataclass
class TerminalEvent:
    event_type: str  # build_fail, build_pass, operator_kill, budget_exceeded
    output: str = ""


@dataclass
class ProbeResult:
    terminal_event: TerminalEvent
    probe_node_id: str | None = None
    messages: list = field(default_factory=list)


async def run_probe(
    llm: AsyncOpenAI,
    model: str,
    sifttext: SiftTextClient,
    context: str,
    parent_id: str,
    kill_event: asyncio.Event | None = None,
    on_event: Callable[[str, dict], Awaitable[None]] | None = None,
) -> ProbeResult:
    """Run a full probe cycle: work phase → terminal event → documentation phase.

    Args:
        llm: OpenAI-compatible async client.
        model: Model identifier.
        sifttext: Initialized SiftTextClient scoped to the bug tree.
        context: Overseer briefing (fills {context} slot in work prompt).
        parent_id: Bug root node ID — probes create children under this.
        probe_number: Probe sequence number for naming.
        kill_event: Set by operator/TUI to kill the probe mid-work.
        on_event: Async callback for TUI. Events:
            ("phase", {"phase": "work"|"document"})
            ("tool_call", {"phase", "name", "args"})
            ("tool_result", {"phase", "name", "result"})
            ("assistant", {"phase", "content"})
            ("terminal", {"event_type", "output"})
            ("done", {"probe_node_id"})
    """
    async def emit(event: str, data: dict) -> None:
        if on_event:
            await on_event(event, data)

    # --- Phase 1: Work ---
    await emit("phase", {"phase": "work"})

    work_prompt = load_prompt("probe_work").replace("{context}", context)
    messages: list[dict] = [{"role": "system", "content": work_prompt}]

    last_build_output = ""
    last_build_passed = False

    while True:
        # Check kill signal
        if kill_event and kill_event.is_set():
            terminal = TerminalEvent("operator_kill", "Killed by operator.")
            break

        try:
            resp = await llm.chat.completions.create(
                model=model,
                messages=messages,
                tools=CODEBASE_TOOLS,
                max_tokens=70_000,
            )
        except BadRequestError as e:
            terminal = TerminalEvent(
                "budget_exceeded",
                f"API rejected request (context too large): {e}",
            )
            break
        if resp.usage:
            await emit("tokens", {
                "phase": "work",
                "prompt_tokens": resp.usage.prompt_tokens,
                "completion_tokens": resp.usage.completion_tokens,
                "total_tokens": resp.usage.total_tokens,
                "reasoning_tokens": getattr(
                    getattr(resp.usage, "completion_tokens_details", None),
                    "reasoning_tokens", None
                ),
            })
        choice = resp.choices[0]
        msg = choice.message
        messages.append(_serialize_message(msg))

        # Enforce 40K context cap — leave headroom for doc phase
        if resp.usage and resp.usage.prompt_tokens > 40_000:
            terminal = TerminalEvent(
                "budget_exceeded",
                f"Context budget: {resp.usage.prompt_tokens}/40000 prompt tokens. Forcing documentation.",
            )
            break

        # Reasoning models (e.g. Qwen3 via Chutes) return both fields
        reasoning = getattr(msg, "reasoning_content", None) or ""
        content = msg.content or ""
        if reasoning:
            await emit("reasoning", {"phase": "work", "content": reasoning})
        if content:
            await emit("assistant", {"phase": "work", "content": content})

        tool_calls = [tc for tc in (msg.tool_calls or []) if tc.function]
        if not tool_calls:
            # Agent stopped on its own — use last known build state
            if last_build_output:
                terminal = TerminalEvent(
                    "build_pass" if last_build_passed else "build_fail",
                    last_build_output,
                )
            else:
                terminal = TerminalEvent("build_pass", "Agent completed without building.")
            break

        for tc in tool_calls:
            name = tc.function.name
            raw = tc.function.arguments or "{}"
            args = json.loads(repair_json(raw, return_objects=False))
            await emit("tool_call", {"phase": "work", "name": name, "args": args})

            try:
                result = await execute_codebase_tool(name, args)
            except Exception as e:
                result = json.dumps({
                    "error": (
                        f"Tool '{name}' crashed: {type(e).__name__}: {e}. "
                        f"You called it with: {json.dumps(args, default=str)}. "
                        f"Check your parameter names and values and try again."
                    )
                })

            await emit("tool_result", {"phase": "work", "name": name, "args": args, "result": result[:500]})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            # Track build results
            is_build = name == "bash" and "cargo build" in args.get("command", "")
            if is_build:
                last_build_output = result
                last_build_passed = _build_passed(result)

    await emit("terminal", {"event_type": terminal.event_type, "output": terminal.output[:300]})

    # --- Phase 2: Document ---
    await emit("phase", {"phase": "document"})

    doc_prompt = (
        load_prompt("probe_doc")
        .replace("{terminal_event_type}", terminal.event_type)
        .replace("{build_output_or_smoke_test_result}", terminal.output[:2000])
        .replace("{parent_id}", parent_id)
    )
    messages.append({"role": "user", "content": doc_prompt})

    probe_node_id = None

    for _ in range(DOC_MAX_TURNS):
        resp = await llm.chat.completions.create(
            model=model,
            messages=messages,
            tools=DOCUMENTATION_TOOLS,
            max_tokens=70_000,
        )
        if resp.usage:
            await emit("tokens", {
                "phase": "document",
                "prompt_tokens": resp.usage.prompt_tokens,
                "completion_tokens": resp.usage.completion_tokens,
                "total_tokens": resp.usage.total_tokens,
                "reasoning_tokens": getattr(
                    getattr(resp.usage, "completion_tokens_details", None),
                    "reasoning_tokens", None
                ),
            })
        choice = resp.choices[0]
        msg = choice.message
        messages.append(_serialize_message(msg))

        doc_reasoning = getattr(msg, "reasoning_content", None) or ""
        doc_content = msg.content or ""
        if doc_reasoning:
            await emit("reasoning", {"phase": "document", "content": doc_reasoning})
        if doc_content:
            await emit("assistant", {"phase": "document", "content": doc_content})

        doc_tool_calls = [tc for tc in (msg.tool_calls or []) if tc.function]
        if not doc_tool_calls:
            break

        for tc in doc_tool_calls:
            name = tc.function.name
            raw = tc.function.arguments or "{}"
            args = json.loads(repair_json(raw, return_objects=False))
            await emit("tool_call", {"phase": "document", "name": name, "args": args})

            try:
                result = await execute_documentation_tool(sifttext, name, args)
            except Exception as e:
                result = json.dumps({
                    "error": (
                        f"Tool '{name}' crashed: {type(e).__name__}: {e}. "
                        f"You called it with: {json.dumps(args, default=str)}. "
                        f"Check your parameter names and values and try again."
                    )
                })

            await emit("tool_result", {"phase": "document", "name": name, "result": result[:500]})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            # Capture the probe node ID from create_node
            if name == "create_node" and "error" not in result.lower():
                node_id = _extract_node_id(result)
                if node_id:
                    probe_node_id = node_id

    result = ProbeResult(
        terminal_event=terminal,
        probe_node_id=probe_node_id,
        messages=messages,
    )
    await emit("done", {"probe_node_id": probe_node_id})
    return result


def _build_passed(output: str) -> bool:
    """Heuristic: cargo build succeeded if no 'error' in output."""
    lower = output.lower()
    if "error[" in lower or "could not compile" in lower:
        return False
    if "finished" in lower or "compiling" in lower:
        return True
    return False


def _extract_node_id(result: str) -> str | None:
    """Try to extract a node UUID from a create_node result."""
    import re
    from lib.config import UUID_RE
    match = UUID_RE.search(result)
    return match.group(0) if match else None


def _serialize_message(msg) -> dict:
    """Convert an OpenAI message object to a dict."""
    content = msg.content or getattr(msg, "reasoning_content", None) or ""
    out: dict = {"role": msg.role, "content": content}
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": _safe_arguments(tc.function.arguments),
                },
            }
            for tc in msg.tool_calls
        ]
    return out


def _safe_arguments(raw: str | None) -> str:
    """Return valid JSON arguments, repairing malformed output from the model."""
    if not raw:
        return "{}"
    try:
        json.loads(raw)
        return raw
    except json.JSONDecodeError:
        return repair_json(raw, return_objects=False)
