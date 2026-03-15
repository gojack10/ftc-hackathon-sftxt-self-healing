"""Async MCP client for SiftText over StreamableHTTP."""

import asyncio
import json
import os
import time

import httpx

from lib.config import SIFTTEXT_ENDPOINT, UUID_RE, console

PROTOCOL_VERSION = "2025-03-26"

WRITE_TOOLS = {
    "ideation_create_node",
    "ideation_add_ruled_out",
    "ideation_add_warning",
    "ideation_crystallize_append",
    "ideation_set_vitals",
    "ideation_link_by_name",
}


def _parse_sse(text: str) -> dict:
    """Parse SSE response text into JSON data from the last 'message' event."""
    data_lines = []
    for line in text.splitlines():
        if line.startswith("data: "):
            data_lines.append(line[6:])
    if data_lines:
        return json.loads(data_lines[-1])
    raise RuntimeError(f"No SSE data lines found in response: {text[:200]}")


class SiftTextClient:
    """Thin async client for SiftText MCP server."""

    def __init__(self, api_key: str | None = None, tree_scope: str | None = None):
        api_key = api_key or os.environ.get("SIFTTEXT_API_KEY")
        if not api_key:
            raise SystemExit("Error: Set SIFTTEXT_API_KEY environment variable")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if tree_scope:
            headers["X-Tree-Include"] = tree_scope

        self._http = httpx.AsyncClient(headers=headers, timeout=60.0)
        self._session_id: str | None = None
        self._initialized = False
        self._request_id = 0
        self._init_lock = asyncio.Lock()

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    async def _post(self, payload: dict) -> dict | None:
        """POST to MCP endpoint. Returns parsed JSON-RPC result, or None for notifications."""
        headers = {}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        resp = await self._http.post(SIFTTEXT_ENDPOINT, json=payload, headers=headers)
        resp.raise_for_status()

        sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid

        if resp.status_code in (202, 204) or not resp.text.strip():
            return None

        ct = resp.headers.get("content-type", "")
        if "text/event-stream" in ct:
            return _parse_sse(resp.text)
        return resp.json()

    async def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        async with self._init_lock:
            if self._initialized:
                return
            init_payload = {
                "jsonrpc": "2.0",
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "ftc-agent", "version": "0.1.0"},
                },
                "id": self._next_id(),
            }
            await self._post(init_payload)

            notif = {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }
            await self._post(notif)
            self._initialized = True

    async def _call_tool(self, tool_name: str, **kwargs) -> str:
        """Call an MCP tool and return the text result.

        Auto-injects pipeline_mode and propagation_check on write tools.
        """
        await self._ensure_initialized()

        if tool_name in WRITE_TOOLS:
            kwargs.setdefault("pipeline_mode", True)
            kwargs.setdefault("propagation_check", "no_propagation: automated agent")

        payload = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": kwargs},
            "id": self._next_id(),
        }
        data = await self._post(payload)

        if not data:
            return ""
        content = data.get("result", {}).get("content", [])
        if content and content[0].get("text"):
            return content[0]["text"]
        return json.dumps(data)

    # --- Read tools ---

    async def get_outline(
        self, tree_id: str, max_depth: int | None = None, node_id: str | None = None
    ) -> str:
        """Fetch tree outline via REST API (plain text, no MCP overhead)."""
        base_url = SIFTTEXT_ENDPOINT.rsplit("/", 1)[0]  # strip /mcp
        params: dict[str, str | int] = {}
        if max_depth is not None:
            params["max_depth"] = max_depth
        if node_id:
            params["node_id"] = node_id
        resp = await self._http.get(
            f"{base_url}/api/trees/{tree_id}/outline", params=params
        )
        resp.raise_for_status()
        return resp.text

    async def get_node(self, node_id: str) -> str:
        return await self._call_tool("ideation_get_node", node_id=node_id)

    async def search(self, query: str, tree_id: str) -> str:
        return await self._call_tool("ideation_search", query=query, tree_id=tree_id)

    # --- Write tools ---

    async def create_node(
        self,
        name: str,
        scope: str,
        parent_id: str,
        tree_id: str | None = None,
        crystallization: str | None = None,
    ) -> str:
        kwargs: dict = {"name": name, "scope": scope, "parent_id": parent_id}
        if tree_id:
            kwargs["tree_id"] = tree_id
        if crystallization:
            kwargs["crystallization"] = crystallization
        return await self._call_tool("ideation_create_node", **kwargs)

    async def add_ruled_out(self, node_id: str, description: str) -> str:
        return await self._call_tool(
            "ideation_add_ruled_out", node_id=node_id, description=description
        )

    async def add_warning(self, node_id: str, warning: str) -> str:
        return await self._call_tool(
            "ideation_add_warning", node_id=node_id, warning=warning
        )

    async def crystallize_append(self, node_id: str, crystallization: str) -> str:
        return await self._call_tool(
            "ideation_crystallize_append",
            node_id=node_id,
            crystallization=crystallization,
        )

    async def resolve(self, node_id: str) -> str:
        return await self._call_tool("ideation_resolve", node_id=node_id)

    async def discard(self, node_id: str, discard_reason: str) -> str:
        return await self._call_tool(
            "ideation_discard", node_id=node_id, reason=discard_reason
        )

    async def link_by_name(
        self, source_node_id: str, target_name: str, section: str = "see_also"
    ) -> str:
        return await self._call_tool(
            "ideation_link_by_name",
            source_node_id=source_node_id,
            target_name=target_name,
            section=section,
        )

    async def close(self) -> None:
        await self._http.aclose()
