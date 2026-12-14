"""
Operon Tools & Model Context Protocol (MCP) Router
Handles tool registry catalog, custom tool requests, remote MCP server connections,
tool discovery, tool approvals, and native Operon MCP endpoint execution.
"""

from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.postgres.database import get_db
from database.postgres.models import (
    Agent,
    AgentVersion,
    AgentTool,
    ToolDefinition,
    ToolRequest,
    MCPServer,
    MCPServerTool,
)
from api.routers.operon_auth import get_current_tenant_session
from services.tool_registry import tool_registry
from services.secret_vault import encrypt_credentials
import uuid
from mcp_servers.mcp_client import MCPClient
from mcp_servers.operon_mcp_server import operon_mcp_server

router = APIRouter(prefix="/api/v1/mcp", tags=["Operon Tools & MCP Servers"])


# -----------------------------------------------------------------------------
# Schemas
# -----------------------------------------------------------------------------

class SubmitToolRequestPayload(BaseModel):
    tool_name: str
    description: str
    use_case: str
    agent_id: Optional[str] = None


class ConnectMCPServerPayload(BaseModel):
    name: str
    server_url: str
    transport_type: str = "sse"  # sse, stdio, stream
    auth_token: Optional[str] = None


class ToolApprovalPayload(BaseModel):
    approved: bool
    permission_policy: Optional[Dict[str, Any]] = None


class CreateCustomToolPayload(BaseModel):
    agent_id: str
    name: str
    description: str
    endpoint_url: str
    method: str = "POST"
    parameters: Dict[str, Any] = {"type": "object", "properties": {}}
    auth_header: Optional[str] = None
    auth_token: Optional[str] = None


# -----------------------------------------------------------------------------
# Endpoints
# -----------------------------------------------------------------------------

@router.get("/tools")
def list_available_tools(category: Optional[str] = None):
    """Retrieve catalog of registered tools in the central Tool Registry."""
    return tool_registry.list_tools(category=category)


@router.get("/tools/custom")
def list_custom_tools(
    agent_id: str,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    org = session["organization"]
    agent = db.query(Agent).filter(Agent.id == agent_id, Agent.organization_id == org.id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    rows = db.query(AgentTool).filter(AgentTool.agent_id == agent_id, AgentTool.enabled == True).all()
    return [
        {key: value for key, value in row.permission_policy["custom_tool"].items() if key != "encrypted_auth_token"} | {"slug": row.tool_slug}
        for row in rows
        if isinstance(row.permission_policy, dict) and isinstance(row.permission_policy.get("custom_tool"), dict)
    ]


@router.post("/tools/custom", status_code=status.HTTP_201_CREATED)
def create_custom_tool(
    payload: CreateCustomToolPayload,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    org = session["organization"]
    agent = db.query(Agent).filter(Agent.id == payload.agent_id, Agent.organization_id == org.id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if payload.method.upper() not in {"POST", "PUT", "PATCH"}:
        raise HTTPException(status_code=400, detail="Custom tool endpoints must use POST, PUT, or PATCH.")
    parsed_url = urlsplit(payload.endpoint_url.strip())
    if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username or parsed_url.password:
        raise HTTPException(status_code=400, detail="Custom tool endpoints must be public HTTPS URLs.")
    if not payload.parameters or payload.parameters.get("type") != "object":
        raise HTTPException(status_code=400, detail="Tool parameters must be a JSON object schema.")
    if not payload.name.strip() or not payload.description.strip():
        raise HTTPException(status_code=400, detail="Tool name and description are required.")
    auth_header = payload.auth_header or "Authorization"
    if not auth_header.replace("-", "").isalnum() or auth_header.lower() in {"host", "content-length", "connection"}:
        raise HTTPException(status_code=400, detail="Enter a valid authentication header name.")
    slug = f"custom_{uuid.uuid4().hex[:16]}"
    custom_tool = {
        "name": payload.name.strip(),
        "description": payload.description.strip(),
        "endpoint_url": payload.endpoint_url.strip(),
        "method": payload.method.upper(),
        "parameters": payload.parameters,
        "auth_header": auth_header,
        "encrypted_auth_token": encrypt_credentials({"token": payload.auth_token}) if payload.auth_token else None,
    }
    row = AgentTool(
        agent_id=agent.id,
        tool_slug=slug,
        enabled=True,
        permission_policy={"custom_tool": custom_tool},
    )
    db.add(row)
    latest = db.query(AgentVersion).filter(AgentVersion.agent_id == agent.id).order_by(AgentVersion.version_number.desc()).first()
    if latest:
        allowed = list(latest.allowed_actions or [])
        if slug not in allowed:
            allowed.append(slug)
        version = AgentVersion(
            agent_id=agent.id,
            version_number=(latest.version_number or 0) + 1,
            instructions=latest.instructions,
            business_rules=latest.business_rules,
            allowed_actions=allowed,
            escalation_rules=latest.escalation_rules,
            model_config_settings=latest.model_config_settings,
        )
        db.add(version)
        agent.current_version_number = version.version_number
    db.commit()
    return {key: value for key, value in custom_tool.items() if key != "encrypted_auth_token"} | {"slug": slug}


@router.post("/tools/request", status_code=status.HTTP_201_CREATED)
def request_new_tool(
    payload: SubmitToolRequestPayload,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Submit a request for an unreleased tool or connector."""
    org = session["organization"]
    tool_req = ToolRequest(
        organization_id=org.id,
        agent_id=payload.agent_id,
        tool_name=payload.tool_name,
        description=payload.description,
        use_case=payload.use_case,
        status="pending",
    )
    db.add(tool_req)
    db.commit()
    db.refresh(tool_req)

    return {
        "id": tool_req.id,
        "tool_name": tool_req.tool_name,
        "status": tool_req.status,
        "message": f"Tool request for '{payload.tool_name}' submitted to platform review queue.",
    }


@router.get("/tools/requests")
def list_tool_requests(
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """List tool requests submitted by this workspace."""
    org = session["organization"]
    reqs = db.query(ToolRequest).filter(ToolRequest.organization_id == org.id).all()
    return [
        {
            "id": r.id,
            "tool_name": r.tool_name,
            "description": r.description,
            "use_case": r.use_case,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in reqs
    ]


@router.get("/servers")
def list_mcp_servers(
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """List connected MCP servers and their discovered tools."""
    org = session["organization"]
    servers = db.query(MCPServer).filter(MCPServer.organization_id == org.id).all()
    result = []
    for s in servers:
        tools = db.query(MCPServerTool).filter(MCPServerTool.mcp_server_id == s.id).all()
        result.append({
            "id": s.id,
            "name": s.name,
            "server_url": s.server_url,
            "transport_type": s.transport_type,
            "status": s.status,
            "discovered_tools": [
                {
                    "id": t.id,
                    "name": t.tool_name,
                    "schema": t.schema,
                    "approved": t.approved,
                }
                for t in tools
            ],
            "created_at": s.created_at.isoformat() if s.created_at else None,
        })
    return result


@router.post("/servers/connect", status_code=status.HTTP_201_CREATED)
async def connect_mcp_server(
    payload: ConnectMCPServerPayload,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Connect to a Model Context Protocol server, run handshake, and discover tools."""
    org = session["organization"]

    # 1. Instantiate MCP Client and discover tools
    client = MCPClient(server_url=payload.server_url, auth_token=payload.auth_token)
    try:
        await client.initialize()
        discovered = await client.list_tools()
    except Exception as exc:
        message = str(exc)
        if "HTTP 405" in message:
            detail = (
                "The MCP endpoint rejected this request (HTTP 405). Enter the server's MCP endpoint, "
                "not a website or plugin page. For Supabase, use https://mcp.supabase.com/mcp."
            )
        elif "HTTP 401" in message or "HTTP 403" in message:
            detail = "The MCP server requires authentication or rejected the token. Check the server auth token."
        elif "Could not reach" in message:
            detail = "Could not reach that MCP server. Check the URL and that the server is publicly reachable."
        else:
            detail = f"Could not connect to the MCP server: {message}"
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail) from exc

    # 2. Persist MCPServer record
    server = MCPServer(
        organization_id=org.id,
        name=payload.name,
        server_url=payload.server_url,
        transport_type=payload.transport_type,
        auth_token=encrypt_credentials({"auth_token": payload.auth_token}) if payload.auth_token else None,
        status="active",
        discovered_tools=[t.dict() for t in discovered],
    )
    db.add(server)
    db.flush()

    # 3. Persist discovered tools in mcp_server_tools
    for tool_info in discovered:
        mcp_tool = MCPServerTool(
            mcp_server_id=server.id,
            tool_name=tool_info.name,
            schema=tool_info.dict(),
            approved=False,  # Security rule: never auto-approve untrusted discovered tools!
        )
        db.add(mcp_tool)

    db.commit()
    db.refresh(server)

    return {
        "id": server.id,
        "name": server.name,
        "server_url": server.server_url,
        "discovered_tools_count": len(discovered),
        "status": server.status,
        "message": f"Successfully connected MCP server and discovered {len(discovered)} tools awaiting customer approval.",
    }


@router.delete("/servers/{server_id}")
def disconnect_mcp_server(
    server_id: str,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Remove a customer-registered MCP server and its discovered tool records."""
    org = session["organization"]
    server = db.query(MCPServer).filter(MCPServer.id == server_id, MCPServer.organization_id == org.id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP server not found.")
    db.query(MCPServerTool).filter(MCPServerTool.mcp_server_id == server.id).delete(synchronize_session=False)
    db.delete(server)
    db.commit()
    return {"id": server_id, "deleted": True}


@router.post("/servers/{server_id}/tools/{tool_id}/approve")
def approve_mcp_tool(
    server_id: str,
    tool_id: str,
    payload: ToolApprovalPayload,
    session: Dict[str, Any] = Depends(get_current_tenant_session),
    db: Session = Depends(get_db),
):
    """Explicitly approve or revoke a discovered tool from an MCP server."""
    org = session["organization"]
    server = db.query(MCPServer).filter(MCPServer.id == server_id, MCPServer.organization_id == org.id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP Server not found.")

    tool = db.query(MCPServerTool).filter(MCPServerTool.id == tool_id, MCPServerTool.mcp_server_id == server.id).first()
    if not tool:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool not found.")

    tool.approved = payload.approved
    if payload.permission_policy:
        tool.permission_policy = payload.permission_policy
    db.commit()

    return {
        "tool_id": tool.id,
        "tool_name": tool.tool_name,
        "approved": tool.approved,
        "message": f"Tool '{tool.tool_name}' approval status updated to {tool.approved}",
    }


@router.post("/operon-server")
async def invoke_native_mcp_server(request: Request):
    """
    Native Operon MCP Server JSON-RPC 2.0 endpoint.
    Exposes Operon tools directly to Claude Desktop, Cursor, and standard MCP clients.
    """
    body = await request.json()
    response = await operon_mcp_server.handle_request(body)
    return response
