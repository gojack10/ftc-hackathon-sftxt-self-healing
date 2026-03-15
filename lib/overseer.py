"""Overseer agent — reads the bug tree and produces a briefing for the next probe."""

import json
from collections.abc import Callable, Awaitable

from openai import AsyncOpenAI

from lib.config import load_prompt
from lib.dispatch import execute_overseer_tool
from lib.sifttext import SiftTextClient
from lib.tools import OVERSEER_TOOLS

MAX_TURNS = 15


async def run_overseer(
    llm: AsyncOpenAI,
    model: str,
    sifttext: SiftTextClient,
    tree_id: str,
    on_event: Callable[[str, dict], Awaitable[None]] | None = None,
) -> str:
    """Run the overseer agent loop. Returns the markdown briefing.

    Args:
        llm: OpenAI-compatible async client.
        model: Model identifier (e.g. "deepseek/deepseek-chat").
        sifttext: Initialized SiftTextClient scoped to the bug tree.
        tree_id: Bug tree UUID.
        on_event: Optional async callback for TUI integration.
            Events: ("tool_call", {name, args}), ("tool_result", {name, result}),
                    ("thinking", {content}), ("briefing", {content})
    """
    system_prompt = load_prompt("overseer")
    messages: list[dict] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "Analyze the bug tree and produce a briefing for the next probe."},
    ]

    async def emit(event: str, data: dict) -> None:
        if on_event:
            await on_event(event, data)

    for _ in range(MAX_TURNS):
        resp = await llm.chat.completions.create(
            model=model,
            messages=messages,
            tools=OVERSEER_TOOLS,
            max_tokens=70_000,
        )
        if resp.usage:
            await emit("tokens", {
                "phase": "overseer",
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

        # Append assistant message to history
        messages.append(_serialize_message(msg))

        # Reasoning models (e.g. Qwen3 via Chutes) return both fields
        reasoning = getattr(msg, "reasoning_content", None) or ""
        content = msg.content or ""
        if reasoning:
            await emit("reasoning", {"phase": "overseer", "content": reasoning})

        tool_calls = [tc for tc in (msg.tool_calls or []) if tc.function]
        if not tool_calls:
            # Final message = the briefing
            await emit("briefing", {"content": content})
            return content

        # Execute each tool call
        for tc in tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments) if tc.function.arguments else {}
            await emit("tool_call", {"name": name, "args": args})

            try:
                result = await execute_overseer_tool(sifttext, tree_id, name, args)
            except Exception as e:
                result = json.dumps({
                    "error": (
                        f"Tool '{name}' crashed: {type(e).__name__}: {e}. "
                        f"You called it with: {json.dumps(args, default=str)}. "
                        f"Check your parameter names and values and try again."
                    )
                })

            await emit("tool_result", {"name": name, "result": result[:500]})

            messages.append(
                {"role": "tool", "tool_call_id": tc.id, "content": result}
            )

    # Exhausted turns — force a final completion without tools
    messages.append(
        {
            "role": "user",
            "content": "You've used all available tool calls. Write your briefing now with the information you have.",
        }
    )
    resp = await llm.chat.completions.create(model=model, messages=messages, max_tokens=70_000)
    if resp.usage:
        await emit("tokens", {
            "phase": "overseer",
            "prompt_tokens": resp.usage.prompt_tokens,
            "completion_tokens": resp.usage.completion_tokens,
            "total_tokens": resp.usage.total_tokens,
            "reasoning_tokens": getattr(
                getattr(resp.usage, "completion_tokens_details", None),
                "reasoning_tokens", None
            ),
        })
    briefing = resp.choices[0].message.content or ""
    await emit("briefing", {"content": briefing})
    return briefing


def _serialize_message(msg) -> dict:
    """Convert an OpenAI message object to a dict for the messages list."""
    content = msg.content or getattr(msg, "reasoning_content", None) or ""
    out: dict = {"role": msg.role, "content": content}
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in msg.tool_calls
        ]
    return out
