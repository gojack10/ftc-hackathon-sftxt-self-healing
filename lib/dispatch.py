"""Tool dispatch — routes LLM tool calls to implementations.

Three dispatchers, one per agent phase. Never mixed.
The harness injects protocol params (tree_id, etc.) so agent prompts stay clean.
"""

import json

from lib import codebase
from lib.sifttext import SiftTextClient


async def execute_documentation_tool(
    client: SiftTextClient, name: str, args: dict
) -> str:
    """Dispatch documentation-phase tool calls to SiftTextClient write methods."""
    match name:
        case "create_node":
            return await client.create_node(
                name=args["name"],
                scope=args["scope"],
                parent_id=args["parent_id"],
                crystallization=args.get("crystallization"),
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
            return json.dumps({"error": f"Unknown documentation tool: {name}"})


async def execute_overseer_tool(
    client: SiftTextClient, tree_id: str, name: str, args: dict
) -> str:
    """Dispatch overseer-phase tool calls to SiftTextClient read methods.

    tree_id is injected by the harness — the overseer prompt doesn't know it.
    """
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
            return json.dumps({"error": f"Unknown overseer tool: {name}"})


async def execute_codebase_tool(name: str, args: dict) -> str:
    """Dispatch probe work-phase tool calls to codebase functions."""
    match name:
        case "read_file":
            return await codebase.read_file(path=args["path"])
        case "list_dir":
            return await codebase.list_dir(path=args.get("path", ""))
        case "search_code":
            return await codebase.search_code(
                pattern=args["pattern"], path=args.get("path")
            )
        case "write_file":
            return await codebase.write_file(path=args["path"], content=args["content"])
        case "cargo_build":
            return await codebase.cargo_build()
        case "cargo_run":
            return await codebase.cargo_run()
        case "server_kill":
            return await codebase.server_kill()
        case "git_commit":
            return await codebase.git_commit(message=args["message"])
        case "git_diff":
            return await codebase.git_diff()
        case _:
            return json.dumps({"error": f"Unknown codebase tool: {name}"})
