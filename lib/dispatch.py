"""Tool dispatch — routes LLM tool calls to implementations.

Single execute_tool dispatcher with code_revoked flag for the two-state
agent lifecycle. When code_revoked=True, code tools (bash, create_file,
replace_in_file) return an error directing the agent to document on tree
and call signal_done.
"""

import json
import re

from lib import codebase
from lib.config import UUID_RE
from lib.sifttext import SiftTextClient
from lib.tools import AGENT_TOOLS, CODE_TOOL_NAMES

_REVOKED_MSG = json.dumps({
    "error": "Code tools revoked. Document findings on tree. Call signal_done."
})

_PROBE_NAME_RE = re.compile(r"^Probe \d+: ")


def _tool_schema(name: str) -> str:
    """Return a human-readable parameter spec for a tool."""
    for t in AGENT_TOOLS:
        fn = t.get("function", {})
        if fn.get("name") == name:
            props = fn.get("parameters", {}).get("properties", {})
            required = set(fn.get("parameters", {}).get("required", []))
            parts = []
            for pname, pdef in props.items():
                req = " (REQUIRED)" if pname in required else " (optional)"
                parts.append(f"  - {pname}: {pdef.get('description', pdef.get('type', '?'))}{req}")
            return "\n".join(parts) if parts else "  (no parameters)"
    return "  (schema not found)"


def _tool_error(name: str, args: dict, error: Exception) -> str:
    """Build a loud, descriptive error message the model can act on."""
    schema = _tool_schema(name)
    return json.dumps({
        "error": (
            f"Tool '{name}' failed: {type(error).__name__}: {error}\n"
            f"You called it with: {json.dumps(args, default=str)}\n"
            f"Expected parameters:\n{schema}\n"
            f"Fix: call '{name}' again with the correct parameter names and types."
        )
    })


async def execute_tool(
    name: str,
    args: dict,
    sifttext: SiftTextClient,
    *,
    code_revoked: bool = False,
    tree_id: str = "",
    parent_id: str = "",
) -> str:
    """Dispatch a tool call. When code_revoked, code tools return an error.

    tree_id and parent_id are force-injected into tree tool calls so the
    model can't hallucinate UUIDs.
    """
    # Code tools gated by revocation flag
    if name in CODE_TOOL_NAMES:
        if code_revoked:
            return _REVOKED_MSG
        try:
            return await _execute_code_tool(name, args)
        except (KeyError, TypeError) as e:
            return _tool_error(name, args, e)

    # signal_done — return signal string for harness to detect
    if name == "signal_done":
        return json.dumps({"signal": "done"})

    # Force-inject tree_id so models can't hallucinate it.
    # parent_id: default to root, but allow agent to nest under existing
    # nodes if it provides a valid UUID (enables tree hierarchy).
    if tree_id:
        if name in ("get_outline", "search"):
            args["tree_id"] = tree_id
    if name == "create_node":
        agent_parent = args.get("parent_id", "")
        if not agent_parent or not UUID_RE.fullmatch(agent_parent):
            args["parent_id"] = parent_id
        # else: agent provided a valid UUID — trust it for nesting

    # Tree tools route through SiftTextClient
    try:
        return await _execute_tree_tool(sifttext, name, args)
    except (KeyError, TypeError) as e:
        return _tool_error(name, args, e)


async def _execute_code_tool(name: str, args: dict) -> str:
    match name:
        case "bash":
            return await codebase.run_bash(command=args["command"])
        case "create_file":
            return await codebase.create_file(
                path=args["path"], content=args["content"]
            )
        case "replace_in_file":
            return await codebase.replace_in_file(
                path=args["path"],
                old_string=args["old_string"],
                new_string=args["new_string"],
            )
        case _:
            return json.dumps({"error": f"Unknown code tool: '{name}'"})


async def _execute_tree_tool(client: SiftTextClient, name: str, args: dict) -> str:
    match name:
        # Read tools
        case "get_outline":
            return await client.get_outline(
                tree_id=args["tree_id"],
                max_depth=args.get("max_depth"),
                node_id=args.get("node_id"),
            )
        case "get_node":
            return await client.get_node(node_id=args["node_id"])
        case "search":
            return await client.search(
                query=args["query"], tree_id=args["tree_id"]
            )
        # Write tools
        case "create_node":
            node_name = args["name"]
            if not _PROBE_NAME_RE.match(node_name):
                return json.dumps({
                    "error": (
                        f"Node name must start with 'Probe N: ' "
                        f"(e.g. 'Probe 4: NBT serialization fix'). "
                        f"Got: '{node_name}'. "
                        f"Use the next available probe number."
                    )
                })
            crystallization = (args.get("crystallization") or "").strip()
            if not crystallization:
                return json.dumps({
                    "error": (
                        "crystallization is required and cannot be empty. "
                        "Include: ### Approach, ### Files Touched, ### Result, "
                        "### Freeform Notes."
                    )
                })
            return await client.create_node(
                name=node_name,
                scope=args["scope"],
                parent_id=args["parent_id"],
                crystallization=crystallization,
            )
        case "add_ruled_out":
            return await client.add_ruled_out(
                node_id=args["node_id"], description=args["description"]
            )
        case "add_warning":
            return await client.add_warning(
                node_id=args["node_id"], warning=args["warning"]
            )
        case "crystallize_append":
            return await client.crystallize_append(
                node_id=args["node_id"], crystallization=args["crystallization"]
            )
        case "mark_resolved":
            return await client.resolve(node_id=args["node_id"])
        case "mark_discarded":
            return await client.discard(
                node_id=args["node_id"], discard_reason=args["discard_reason"]
            )
        case _:
            available = [t["function"]["name"] for t in AGENT_TOOLS]
            return json.dumps({
                "error": (
                    f"Unknown tool: '{name}'. "
                    f"Available tools: {', '.join(available)}."
                )
            })
