"""Client for remote Model Context Protocol servers over Streamable HTTP."""

import json
import logging
from typing import Any, Dict, List, Optional

import httpx

from mcp_servers.mcp_protocol import MCPRequest, MCPToolCallResult, MCPToolInfo

logger = logging.getLogger("operon.mcp_client")


class MCPHTTPError(RuntimeError):
    def __init__(self, operation: str, status_code: int, message: str = ""):
        self.operation = operation
        self.status_code = status_code
        super().__init__(f"MCP {operation} request returned HTTP {status_code}" + (f": {message}" if message else ""))


class MCPClient:
    """Small Streamable HTTP MCP client with optional bearer-token auth."""

    PROTOCOL_VERSION = "2025-03-26"

    def __init__(self, server_url: str, auth_token: Optional[str] = None, timeout: float = 15.0):
        self.server_url = server_url.rstrip("/")
        self.auth_token = auth_token
        self.timeout = timeout
        self.protocol_version = self.PROTOCOL_VERSION
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.auth_token:
            self.headers["Authorization"] = f"Bearer {self.auth_token}"

    @staticmethod
    def _decode_response(response: httpx.Response) -> Dict[str, Any]:
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" not in content_type:
            return response.json()

        # Streamable HTTP responses may carry the JSON-RPC message in an SSE data event.
        messages = []
        for event in response.text.split("\n\n"):
            data_lines = [line[5:].strip() for line in event.splitlines() if line.startswith("data:")]
            if data_lines:
                try:
                    messages.append(json.loads("\n".join(data_lines)))
                except json.JSONDecodeError:
                    continue
        if not messages:
            raise RuntimeError("MCP server returned an empty or invalid event stream.")
        return messages[-1]

    async def _post(self, payload: Dict[str, Any], operation: str) -> Dict[str, Any]:
        headers = dict(self.headers)
        if operation != "initialize":
            headers["MCP-Protocol-Version"] = self.protocol_version
        try:
            async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
                response = await client.post(self.server_url, json=payload, headers=headers)
        except httpx.RequestError as exc:
            logger.warning("MCP %s request failed (%s)", operation, type(exc).__name__)
            raise RuntimeError(f"Could not reach the MCP server during {operation}.") from exc

        if response.status_code not in (200,):
            raise MCPHTTPError(operation, response.status_code)
        return self._decode_response(response)

    async def initialize(self) -> Dict[str, Any]:
        payload = MCPRequest(
            id="init-1",
            method="initialize",
            params={
                "protocolVersion": self.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "Operon-Agent-Runtime", "version": "1.0.0"},
            },
        ).model_dump()
        try:
            data = await self._post(payload, "initialize")
        except Exception as exc:
            raise RuntimeError(f"MCP server initialization failed: {exc}") from exc
        if data.get("error"):
            raise RuntimeError(f"MCP server rejected initialization: {data['error']}")
        result = data.get("result", {})
        self.protocol_version = result.get("protocolVersion", self.PROTOCOL_VERSION)
        return result

    async def list_tools(self) -> List[MCPToolInfo]:
        payload = MCPRequest(id="list-tools-1", method="tools/list", params={}).model_dump()
        try:
            data = await self._post(payload, "tools/list")
            if data.get("error"):
                raise RuntimeError(str(data["error"]))
            tools_raw = data.get("result", {}).get("tools", [])
            return [
                MCPToolInfo(
                    name=tool.get("name"),
                    description=tool.get("description", ""),
                    inputSchema=tool.get("inputSchema", {}),
                )
                for tool in tools_raw
            ]
        except Exception as exc:
            raise RuntimeError(f"Could not discover tools from MCP server: {exc}") from exc

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> MCPToolCallResult:
        payload = MCPRequest(
            id=f"call-{tool_name}",
            method="tools/call",
            params={"name": tool_name, "arguments": arguments},
        ).model_dump()
        try:
            data = await self._post(payload, "tools/call")
            if data.get("error"):
                return MCPToolCallResult(content=[{"type": "text", "text": str(data["error"])}], isError=True)
            result = data.get("result", {})
            return MCPToolCallResult(content=result.get("content", []), isError=result.get("isError", False))
        except Exception as exc:
            logger.warning("MCP tool call failed (%s)", type(exc).__name__)
            return MCPToolCallResult(content=[{"type": "text", "text": str(exc)}], isError=True)
