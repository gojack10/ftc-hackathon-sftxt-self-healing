"""Tool dispatch — routes LLM tool calls to implementations.

Three dispatchers, one per agent phase. Never mixed.
The harness injects protocol params (tree_id, etc.) so agent prompts stay clean.
"""

import json
import re

from lib import codebase
from lib.sifttext import SiftTextClient
from lib.tools import CODEBASE_TOOLS, DOCUMENTATION_TOOLS, OVERSEER_TOOLS


def _tool_schema(name: str, tool_list: list[dict]) -> str:
    """Return a human-readable parameter spec for a tool."""
    for t in tool_list:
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


def _tool_error(name: str, args: dict, error: Exception, tool_list: list[dict]) -> str:
    """Build a loud, descriptive error message the model can act on."""
    schema = _tool_schema(name, tool_list)
    return json.dumps({
        "error": (
            f"Tool '{name}' failed: {type(error).__name__}: {error}\n"
            f"You called it with: {json.dumps(args, default=str)}\n"
            f"Expected parameters:\n{schema}\n"
            f"Fix: call '{name}' again with the correct parameter names and types."
        )
    })

_PROBE_NAME_RE = re.compile(r"^Probe \d+: ")


async def execute_documentation_tool(
    client: SiftTextClient, name: str, args: dict
) -> str:
    """Dispatch documentation-phase tool calls to SiftTextClient write methods."""
    try:
        return await _execute_documentation_tool_inner(client, name, args)
    except (KeyError, TypeError) as e:
        return _tool_error(name, args, e, DOCUMENTATION_TOOLS)


async def _execute_documentation_tool_inner(
    client: SiftTextClient, name: str, args: dict
) -> str:
    match name:
        case "create_node":
            node_name = args["name"]
            if not _PROBE_NAME_RE.match(node_name):
                return json.dumps({
                    "error": (
                        f"Node name must start with 'Probe N: ' "
                        f"(e.g. 'Probe 4: NBT serialization fix'). "
                        f"Got: '{node_name}'. "
                        f"Check the overseer briefing for your probe number."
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
            available = [t["function"]["name"] for t in DOCUMENTATION_TOOLS]
            return json.dumps({
                "error": (
                    f"Unknown documentation tool: '{name}'. "
                    f"Available tools in this phase: {', '.join(available)}. "
                    f"If you need bash/create_file/replace_in_file, those are only "
                    f"available during the WORK phase (which has ended)."
                )
            })


async def execute_overseer_tool(
    client: SiftTextClient, tree_id: str, name: str, args: dict
) -> str:
    """Dispatch overseer-phase tool calls to SiftTextClient read methods.

    tree_id is injected by the harness — the overseer prompt doesn't know it.
    """
    try:
        return await _execute_overseer_tool_inner(client, tree_id, name, args)
    except (KeyError, TypeError) as e:
        return _tool_error(name, args, e, OVERSEER_TOOLS)


async def _execute_overseer_tool_inner(
    client: SiftTextClient, tree_id: str, name: str, args: dict
) -> str:
    match name:
        case "get_outline":
            return await client.get_outline(
                tree_id=tree_id, node_id=args.get("node_id")
            )
        case "read_node":
            return await client.get_node(node_id=args["node_id"])
        case "search_tree":
            return await client.search(query=args["query"], tree_id=tree_id)
        case _:
            available = [t["function"]["name"] for t in OVERSEER_TOOLS]
            return json.dumps({
                "error": (
                    f"Unknown overseer tool: '{name}'. "
                    f"Available tools: {', '.join(available)}."
                )
            })


async def execute_codebase_tool(name: str, args: dict) -> str:
    """Dispatch probe work-phase tool calls to codebase functions."""
    try:
        return await _execute_codebase_tool_inner(name, args)
    except (KeyError, TypeError) as e:
        return _tool_error(name, args, e, CODEBASE_TOOLS)


async def _execute_codebase_tool_inner(name: str, args: dict) -> str:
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
            available = [t["function"]["name"] for t in CODEBASE_TOOLS]
            return json.dumps({
                "error": (
                    f"Unknown tool: '{name}'. "
                    f"Available tools in work phase: {', '.join(available)}."
                )
            })
