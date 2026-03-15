"""Probe agent — single-phase loop with token-based code revocation."""

import asyncio
import json
from json_repair import repair_json
from dataclasses import dataclass, field
from collections.abc import Callable, Awaitable

from openai import AsyncOpenAI, BadRequestError

from lib.config import load_prompt
from lib.dispatch import execute_tool
from lib.sifttext import SiftTextClient
from lib.tools import AGENT_TOOLS


@dataclass
class ProbeResult:
    probe_node_id: str | None = None
    messages: list = field(default_factory=list)


async def run_probe(
    llm: AsyncOpenAI,
    model: str,
    sifttext: SiftTextClient,
    parent_id: str,
    sifttext_tree_id: str = "",
    probe_num: int = 1,
    kill_event: asyncio.Event | None = None,
    on_event: Callable[[str, dict], Awaitable[None]] | None = None,
    human_input_queue: asyncio.Queue | None = None,
) -> ProbeResult:
    """Run a single-phase probe with token-based code revocation.

    The agent gets all tools (code + tree). When prompt_tokens exceeds 50k,
    code tools are revoked — the agent can only write to the tree and call
    signal_done. When signal_done is called, the loop breaks.

    Args:
        llm: OpenAI-compatible async client.
        model: Model identifier.
        sifttext: Initialized SiftTextClient scoped to the bug tree.
        parent_id: Bug root node ID — probes create children under this.
        sifttext_tree_id: Bug tree UUID — force-injected into all tree tool calls.
        probe_num: Which probe number this is (1-indexed). Used to signal
            when the agent should shift from investigation to implementation.
        kill_event: Set by operator/TUI to kill the probe mid-work.
        on_event: Async callback for TUI/console events.
    """
    async def emit(event: str, data: dict) -> None:
        if on_event:
            await on_event(event, data)

    work_prompt = load_prompt("probe_work")
    work_prompt += (
        f"\n\n## Tree Context\n"
        f"- tree_id: `{sifttext_tree_id}`\n"
        f"- root node (parent_id for your probe node): `{parent_id}`\n"
        f"These are auto-injected into tool calls. You do NOT need to provide them.\n"
        f"\n## You are Probe {probe_num}\n"
    )
    if probe_num >= 3:
        work_prompt += (
            f"There have been {probe_num - 1} probes before you. "
            f"The territory has been mapped. Read the tree, then WRITE CODE "
            f"and run `cargo build` to fix the bug. Do not just investigate — "
            f"implement a fix based on what previous probes discovered.\n"
        )
    messages: list[dict] = [
        {"role": "system", "content": work_prompt},
        {"role": "user", "content": "Begin."},
    ]

    code_revoked = False
    probe_node_id = None
    nudge_count = 0

    while True:
        if kill_event and kill_event.is_set():
            break

        try:
            resp = await llm.chat.completions.create(
                model=model,
                messages=messages,
                tools=AGENT_TOOLS,
                max_tokens=70_000,
            )
        except BadRequestError as e:
            # Bug 3 fix: trim context and retry instead of instant death
            if "context_length" in str(e).lower() and len(messages) > 4:
                await emit("error", {"message": f"Context overflow, trimming: {e}"})
                messages = messages[:1] + messages[-4:]
                messages.append({
                    "role": "user",
                    "content": (
                        "Context was truncated due to length limits. "
                        "Create a node with your findings using create_node, "
                        "then call signal_done."
                    ),
                })
                continue
            await emit("error", {"message": f"API rejected request: {e}"})
            break

        if resp.usage:
            await emit("tokens", {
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

        # Check guardrail BEFORE processing tools so code_revoked is set,
        # but inject the user message AFTER tool results to keep message
        # order valid (tool results must follow assistant tool_calls).
        guardrail_fired_this_turn = False
        if resp.usage and resp.usage.prompt_tokens > 30_000 and not code_revoked:
            code_revoked = True
            guardrail_fired_this_turn = True
            await emit("guardrail", {"prompt_tokens": resp.usage.prompt_tokens})

        reasoning = getattr(msg, "reasoning_content", None) or ""
        content = msg.content or ""
        if reasoning:
            await emit("reasoning", {"content": reasoning})
        if content:
            await emit("assistant", {"content": content})

        tool_calls = [tc for tc in (msg.tool_calls or []) if tc.function]

        if not tool_calls:
            if not code_revoked:
                break  # Pre-guardrail: text-only means agent is done
            # Post-guardrail: model responded with text instead of tools — nudge it
            nudge_count += 1
            if nudge_count > 3:
                await emit("error", {"message": "Probe failed to document after 3 nudges"})
                break
            messages.append({
                "role": "user",
                "content": (
                    "You must call create_node to document your findings, "
                    "then call signal_done. Do not respond with text — use tools."
                ),
            })
            continue

        done = False
        for tc in tool_calls:
            name = tc.function.name
            raw = tc.function.arguments or "{}"
            args = json.loads(repair_json(raw, return_objects=False))
            await emit("tool_call", {"name": name, "args": args})

            # request_human_test: block until human responds
            if name == "request_human_test":
                msg_text = args.get("message", "Please test and report results.")
                await emit("smoketest", {"message": msg_text})
                if human_input_queue:
                    human_response = await human_input_queue.get()
                    result = json.dumps({"human_response": human_response})
                else:
                    result = json.dumps({
                        "error": "No human input channel available. "
                        "Document your findings and call signal_done."
                    })
            else:
                try:
                    result = await execute_tool(
                        name, args, sifttext,
                        code_revoked=code_revoked,
                        tree_id=sifttext_tree_id,
                        parent_id=parent_id,
                    )
                except Exception as e:
                    result = json.dumps({
                        "error": (
                            f"Tool '{name}' crashed: {type(e).__name__}: {e}. "
                            f"You called it with: {json.dumps(args, default=str)}. "
                            f"Check your parameter names and values and try again."
                        )
                    })

            await emit("tool_result", {"name": name, "args": args, "result": result[:500]})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

            # Require node creation before accepting signal_done
            if name == "signal_done":
                if probe_node_id is None:
                    messages[-1]["content"] = json.dumps({
                        "error": "You must call create_node before signal_done. "
                        "Document your findings first."
                    })
                elif '"signal": "done"' in result:
                    done = True

            # Track created nodes
            if name == "create_node" and "error" not in result.lower():
                nid = _extract_node_id(result)
                if nid:
                    probe_node_id = nid

        # Inject guardrail message AFTER tool results so message order is valid
        if guardrail_fired_this_turn:
            messages.append({
                "role": "user",
                "content": (
                    f"⚠️ TOKEN GUARDRAIL: You are at {resp.usage.prompt_tokens} "
                    f"prompt tokens. Code tools (bash, create_file, replace_in_file) "
                    f"are now REVOKED. You MUST: 1) call create_node to document "
                    f"your findings, 2) call signal_done to exit. Do this NOW."
                ),
            })

        if done:
            break

    await emit("done", {"probe_node_id": probe_node_id})
    return ProbeResult(probe_node_id=probe_node_id, messages=messages)


def _extract_node_id(result: str) -> str | None:
    """Try to extract a node UUID from a create_node result."""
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
