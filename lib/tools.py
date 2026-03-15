"""OpenAI function calling tool definitions for each agent phase."""

DOCUMENTATION_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_node",
            "description": "Create a probe result node documenting what you tried.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Node name, e.g. 'Probe 3: NBT Format Fix'"},
                    "scope": {"type": "string", "description": "What this probe explored"},
                    "parent_id": {"type": "string", "description": "Parent node UUID (bug root or your probe node)"},
                    "crystallization": {"type": "string", "description": "Detailed findings, code changes, build output"},
                },
                "required": ["name", "scope", "parent_id"],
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
]

OVERSEER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_outline",
            "description": "Get tree structure: node names, statuses, IDs, child counts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string", "description": "Focus on subtree. Omit for full tree."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_node",
            "description": "Read full node: scope, crystallization, warnings, ruled_out, links.",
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
            "name": "search_tree",
            "description": "Search nodes by keyword or concept.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                },
                "required": ["query"],
            },
        },
    },
]

CODEBASE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file contents from the Pumpkin codebase.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from Pumpkin root"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List directory contents.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from Pumpkin root. Empty for root."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Search codebase with ripgrep pattern.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Regex pattern to search for"},
                    "path": {"type": "string", "description": "Limit search to this subdirectory. Omit for full codebase."},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write content to a file in the Pumpkin codebase.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from Pumpkin root"},
                    "content": {"type": "string", "description": "Full file content to write"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cargo_build",
            "description": "Run cargo build and return output. Use to verify your changes compile.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cargo_run",
            "description": "Start the Pumpkin server. Use after a successful build for smoke testing.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "server_kill",
            "description": "Kill the running Pumpkin server process.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_commit",
            "description": "Stage all changes and commit with the given message.",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Commit message"},
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Show current unstaged and staged changes.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]
