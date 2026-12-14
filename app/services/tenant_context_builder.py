"""
Shared TenantContext builder for Operon agent runs, public API invocations, and previews.
Binds the tenant's own data sources, knowledge bases, MCP servers, and custom tools.
"""

from typing import Optional
from sqlalchemy.orm import Session

from agents.context import TenantContext
from database.postgres.models import (
    Agent,
    AgentTool,
    AgentVersion,
    DataSource,
    IntegrationConnection,
    MCPServer,
    MCPServerTool,
)
from services.secret_vault import decrypt_credentials


def build_tenant_context(
    *,
    db: Session,
    agent: Agent,
    version: Optional[AgentVersion],
    run_id: str,
    branch_id: Optional[str] = None,
    integration_context: Optional[list] = None,
) -> TenantContext:
    """Build a strictly tenant-isolated TenantContext for an agent execution."""
    org_id = agent.organization_id
    model_settings = (version.model_config_settings or {}) if version else {}

    if integration_context is None:
        integrations = db.query(IntegrationConnection).filter(IntegrationConnection.organization_id == org_id).all()
        integration_context = [
            {"id": ic.id, "provider_key": ic.provider_key, "name": ic.name, "status": ic.status}
            for ic in integrations
        ]

    data_source_ids = model_settings.get("data_source_ids")
    data_source_query = db.query(DataSource).filter(DataSource.organization_id == org_id)
    if isinstance(data_source_ids, list):
        data_source_query = (
            data_source_query.filter(DataSource.id.in_(data_source_ids))
            if data_source_ids
            else data_source_query.filter(DataSource.id == "")
        )
    data_sources = data_source_query.all()

    mcp_servers = db.query(MCPServer).filter(MCPServer.organization_id == org_id, MCPServer.status == "active").all()

    allowed_actions = list(version.allowed_actions) if version and isinstance(version.allowed_actions, list) else []
    if any(ds.connection_ref for ds in data_sources) and "query_approved_database" not in allowed_actions:
        allowed_actions.append("query_approved_database")
    if model_settings.get("knowledge_index_ids") and "search_knowledge" not in allowed_actions:
        allowed_actions.append("search_knowledge")

    custom_tools = [
        {**row.permission_policy.get("custom_tool"), "slug": row.tool_slug}
        for row in db.query(AgentTool).filter(AgentTool.agent_id == agent.id, AgentTool.enabled == True).all()
        if isinstance(row.permission_policy, dict) and isinstance(row.permission_policy.get("custom_tool"), dict)
    ]

    mcp_server_configs = []
    for server in mcp_servers:
        approved_mcp_tools = db.query(MCPServerTool).filter(
            MCPServerTool.mcp_server_id == server.id,
            MCPServerTool.approved == True,
        ).all()
        for mcp_tool in approved_mcp_tools:
            schema = mcp_tool.schema or {}
            custom_tools.append({
                "slug": f"mcp_{server.id}_{mcp_tool.tool_name}",
                "name": mcp_tool.tool_name,
                "description": schema.get("description", "Tool provided by an MCP server."),
                "parameters": schema.get("inputSchema") or schema.get("input_schema") or {"type": "object", "properties": {}},
                "category": "mcp",
            })
        mcp_server_configs.append({
            "id": server.id,
            "server_url": server.server_url,
            "auth_token": (
                decrypt_credentials(server.auth_token).get("auth_token")
                if server.auth_token and server.auth_token.startswith("gAAAA")
                else server.auth_token
            ),
            "approved_tools": [t.tool_name for t in approved_mcp_tools],
        })

    return TenantContext(
        run_id=run_id,
        organization_id=org_id,
        agent_id=agent.id,
        version_id=version.id if version else None,
        template_key=agent.template_key,
        branch_id=branch_id,
        allowed_tools=allowed_actions,
        data_sources=[
            {
                "id": ds.id,
                "name": ds.name,
                "source_type": ds.source_type,
                "status": ds.status,
                "connection_ref": ds.connection_ref,
                "schema_config": ds.schema_config or {},
            }
            for ds in data_sources
        ],
        integrations=integration_context,
        mcp_servers=mcp_server_configs,
        custom_tools=custom_tools,
        instructions=version.instructions if version else "",
        business_rules=version.business_rules if version else {},
        escalation_rules=version.escalation_rules if version else {},
        model_config_settings=model_settings,
    )
