"""OpenAI function calling tool definitions for the agent.

Single flat AGENT_TOOLS list. Code tools are gated at dispatch time via
code_revoked flag, not by tool visibility.
"""

AGENT_TOOLS = [
    # --- Tree-read tools ---
    {
        "type": "function",
        "function": {
            "name": "get_outline",
            "description": "Get the tree outline. Shows node hierarchy with status and micro_summaries.",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_depth": {"type": "integer", "description": "Max depth to show (default 2)"},
                    "node_id": {"type": "string", "description": "Start from this node instead of root"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_node",
            "description": "Get full details of a node: scope, crystallization, vitals, children, links.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the node"},
                },
                "required": ["node_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Search nodes by content. Uses semantic + keyword matching.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                },
                "required": ["query"],
            },
        },
    },
    # --- Tree-write tools ---
    {
        "type": "function",
        "function": {
            "name": "create_node",
            "description": "Create a probe result node documenting what you tried.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Descriptive node name, e.g. 'NBT Format Fix Attempt'"},
                    "scope": {"type": "string", "description": "What this probe explored"},
                    "parent_id": {"type": "string", "description": "UUID of parent node. Use root for new topics, or an existing node UUID to nest under a related finding."},
                    "crystallization": {"type": "string", "description": "Detailed findings, code changes, build output"},
                },
                "required": ["name", "scope", "crystallization"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_ruled_out",
            "description": "Mark an approach as tried and rejected. Future agents will see this and avoid repeating it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the probe node"},
                    "description": {"type": "string", "description": "What was tried and why it failed"},
                },
                "required": ["node_id", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_warning",
            "description": "Flag a constraint or gotcha for future agents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the probe node"},
                    "warning": {"type": "string", "description": "Constraint or danger to flag"},
                },
                "required": ["node_id", "warning"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crystallize_append",
            "description": "Append documentation to a node. Use for detailed findings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the node"},
                    "crystallization": {"type": "string", "description": "Content to append"},
                },
                "required": ["node_id", "crystallization"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_resolved",
            "description": "Mark node as resolved. Use when your fix works.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the node"},
                },
                "required": ["node_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_discarded",
            "description": "Mark node as dead end. Use when approach is completely unviable.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "UUID of the node"},
                    "discard_reason": {"type": "string", "description": "Why this path was abandoned"},
                },
                "required": ["node_id", "discard_reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "link_by_name",
            "description": (
                "Create a cross-reference between two nodes. Use to connect "
                "constraints to the approaches they affect, or relate findings "
                "across different probes. Links build the constraint web — "
                "hierarchy alone isn't enough."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "source_node_id": {
                        "type": "string",
                        "description": "UUID of the node to link FROM",
                    },
                    "target_name": {
                        "type": "string",
                        "description": "Exact name of the node to link TO",
                    },
                    "section": {
                        "type": "string",
                        "description": "Where to place link: 'see_also' (default) or 'crystallization'",
                        "enum": ["see_also", "crystallization"],
                    },
                },
                "required": ["source_node_id", "target_name"],
            },
        },
    },
    # --- Code tools ---
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": (
                "Run a bash command in the Pumpkin codebase root directory. "
                "Output is truncated to the last 20K chars (~5K tokens) if too long. "
                "Allowed: cat, head, tail, grep, find, ls, wc, sed, awk, sort, uniq, cut, tr, "
                "file, stat, echo, pwd, cargo, git, kill, lsof, diff, timeout. "
                "Pipes (|), chaining (&&, ;) supported. "
                "No file writes through bash — use create_file / replace_in_file instead. "
                "Destructive git commands (reset --hard, checkout, clean) are blocked. "
                "cargo: never use --workspace, --all, or --quiet. Just 'cargo build' or 'cargo build -p pumpkin-world'. "
                "Examples: "
                "'cargo build', "
                "'git add -A && git commit -m \"fix: shulker box\"', "
                "'grep -rn \"ShulkerBox\" pumpkin/src --include=\"*.rs\" | head -20', "
                "'sed -n \"100,150p\" pumpkin/src/block/mod.rs'"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The bash command to run"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": (
                "Create a new file in the Pumpkin codebase. "
                "Fails if the file already exists — use replace_in_file for edits."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from Pumpkin root"},
                    "content": {"type": "string", "description": "Full file content"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "replace_in_file",
            "description": (
                "Replace text in an existing file. MUST read the file first with bash (cat/sed -n/head). "
                "Copy the exact text you want to change into old_string, put the modified version in new_string. "
                "Whitespace-tolerant: handles trailing whitespace and indentation differences. "
                "old_string must match exactly ONE location — if ambiguous, include more surrounding lines."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from Pumpkin root"},
                    "old_string": {"type": "string", "description": "Exact text to find (copy from file)"},
                    "new_string": {"type": "string", "description": "Replacement text"},
                },
                "required": ["path", "old_string", "new_string"],
            },
        },
    },
    # --- Control ---
    {
        "type": "function",
        "function": {
            "name": "request_human_test",
            "description": (
                "PAUSE and ask the human operator to test something you cannot verify "
                "yourself (e.g. start a server, check UI behavior, reproduce a bug). "
                "Your message is displayed to the operator. Execution blocks until they "
                "respond with their observations. Use this after a successful build when "
                "the fix needs real-world verification."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "What to test and what to look for. Be specific.",
                    },
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "signal_done",
            "description": "Signal that you are finished. Call this when your work is complete.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

# Subsets for dispatch-level gating
CODE_TOOL_NAMES = frozenset({"bash", "create_file", "replace_in_file"})
