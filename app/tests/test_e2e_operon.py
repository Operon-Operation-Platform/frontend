import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

# Ensure app/ is on sys.path and use an isolated SQLite database for tests
APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_TEST_DB_DIR = tempfile.mkdtemp(prefix="operon_e2e_")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TEST_DB_DIR) / 'operon_platform.db'}"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-operon-e2e-suite-32bytes")

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402
from database.postgres.database import ensure_database_schema, get_db_ctx  # noqa: E402
from database.postgres.models import DataSource, ExecutionStep  # noqa: E402


def _create_external_sqlite_db(path: Path, table_name: str, rows: list[tuple[int, str, str]]) -> str:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            f"CREATE TABLE {table_name} (id INTEGER PRIMARY KEY, name TEXT NOT NULL, tier TEXT NOT NULL)"
        )
        conn.executemany(
            f"INSERT INTO {table_name} (id, name, tier) VALUES (?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()
    return f"sqlite:///{path.as_posix()}"


class _FakeToolCall:
    def __init__(self, call_id: str, name: str, arguments: dict):
        self.id = call_id
        self.function = SimpleNamespace(name=name, arguments=json.dumps(arguments))

    def model_dump(self, exclude_none: bool = True):
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.function.name, "arguments": self.function.arguments},
        }


class OperonEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_database_schema()
        cls.client = TestClient(app)

        # Create separate external SQLite databases for User A and User B
        cls.ext_db_a_path = Path(_TEST_DB_DIR) / "tenant_a_ext.db"
        cls.ext_db_b_path = Path(_TEST_DB_DIR) / "tenant_b_ext.db"
        cls.ext_uri_a = _create_external_sqlite_db(
            cls.ext_db_a_path,
            "customers",
            [(1, "Alice Corp", "enterprise"), (2, "Beta LLC", "pro")],
        )
        cls.ext_uri_b = _create_external_sqlite_db(
            cls.ext_db_b_path,
            "orders",
            [(101, "Order-B-101", "paid")],
        )

    def _signup_and_headers(self, email: str, org_name: str) -> dict:
        res = self.client.post(
            "/api/v1/auth/signup",
            json={
                "email": email,
                "password": "StrongPassword123!",
                "full_name": org_name + " Owner",
                "company_name": org_name,
            },
        )
        self.assertIn(res.status_code, (200, 201), res.text)
        data = res.json()
        return {
            "Authorization": f"Bearer {data['access_token']}",
            "X-Workspace-Id": data["active_workspace"]["id"],
        }

    def test_full_end_to_end_multi_tenant_workflow(self):
        # 1. Create two isolated users / workspaces
        headers_a = self._signup_and_headers("alice_e2e@example.com", "Alice Org")
        headers_b = self._signup_and_headers("bob_e2e@example.com", "Bob Org")

        # 2. Test external DB connectivity (bad URI vs valid Tenant A & B DBs)
        bad_test = self.client.post(
            "/api/v1/datasources/test",
            headers=headers_a,
            json={"name": "Bad DB", "source_type": "postgres", "connection_uri": "invalid://uri"},
        )
        self.assertEqual(bad_test.status_code, 200)
        self.assertFalse(bad_test.json()["success"])

        test_a = self.client.post(
            "/api/v1/datasources/test",
            headers=headers_a,
            json={
                "name": "Alice External DB",
                "source_type": "sqlite",
                "connection_uri": self.ext_uri_a,
                "allowlisted_tables": ["customers"],
                "read_only": True,
            },
        )
        self.assertEqual(test_a.status_code, 200, test_a.text)
        self.assertTrue(test_a.json()["success"])
        self.assertEqual(test_a.json()["status"], "CONNECTED")
        self.assertIn("customers", test_a.json()["discovered_tables"])

        # Connect Tenant A DB and Tenant B DB
        ds_a_res = self.client.post(
            "/api/v1/datasources",
            headers=headers_a,
            json={
                "name": "Alice External DB",
                "source_type": "sqlite",
                "connection_uri": self.ext_uri_a,
                "allowlisted_tables": ["customers"],
                "read_only": True,
            },
        )
        self.assertEqual(ds_a_res.status_code, 201, ds_a_res.text)
        ds_a = ds_a_res.json()
        self.assertEqual(ds_a["status"], "connected")
        self.assertTrue(ds_a["has_connection_uri"])

        ds_b_res = self.client.post(
            "/api/v1/datasources",
            headers=headers_b,
            json={
                "name": "Bob External DB",
                "source_type": "sqlite",
                "connection_uri": self.ext_uri_b,
                "allowlisted_tables": ["orders"],
                "read_only": True,
            },
        )
        self.assertEqual(ds_b_res.status_code, 201, ds_b_res.text)
        ds_b = ds_b_res.json()

        # Verify encrypted at rest in platform DB and tenant isolation on list
        with get_db_ctx() as db:
            row_a = db.query(DataSource).filter(DataSource.id == ds_a["id"]).first()
            self.assertIsNotNone(row_a.connection_ref)
            self.assertTrue(row_a.connection_ref.startswith("gAAAA"))

        list_a = self.client.get("/api/v1/datasources", headers=headers_a).json()
        list_b = self.client.get("/api/v1/datasources", headers=headers_b).json()
        self.assertEqual([d["id"] for d in list_a], [ds_a["id"]])
        self.assertEqual([d["id"] for d in list_b], [ds_b["id"]])

        # Verify re-testing saved data source works and Tenant B cannot access Tenant A's DB
        retest_a = self.client.post(f"/api/v1/datasources/{ds_a['id']}/test", headers=headers_a)
        self.assertEqual(retest_a.status_code, 200)
        self.assertTrue(retest_a.json()["success"])
        cross_test = self.client.post(f"/api/v1/datasources/{ds_a['id']}/test", headers=headers_b)
        self.assertEqual(cross_test.status_code, 404)

        # 3. Knowledge bases per user
        kb_a_res = self.client.post(
            "/api/v1/datasources/knowledge",
            headers=headers_a,
            json={
                "name": "Alice Support KB",
                "retrieval_mode": "keyword",
                "documents": [
                    {"title": "SLA Policy", "content": "Enterprise tier customers receive 15-minute SLA response."}
                ],
            },
        )
        self.assertEqual(kb_a_res.status_code, 201, kb_a_res.text)
        kb_a = kb_a_res.json()

        kb_b_res = self.client.post(
            "/api/v1/datasources/knowledge",
            headers=headers_b,
            json={
                "name": "Bob Private KB",
                "retrieval_mode": "keyword",
                "documents": [
                    {"title": "Bob Secret", "content": "Bob secret order policy zebra-999."}
                ],
            },
        )
        self.assertEqual(kb_b_res.status_code, 201, kb_b_res.text)

        # Query KB as Alice: finds Alice SLA, does NOT find Bob's zebra-999
        q_a = self.client.post("/api/v1/datasources/query", headers=headers_a, json={"query": "SLA enterprise"})
        self.assertEqual(q_a.status_code, 200)
        self.assertEqual(len(q_a.json()["results"]), 1)
        q_a_leak = self.client.post("/api/v1/datasources/query", headers=headers_a, json={"query": "zebra-999"})
        self.assertEqual(len(q_a_leak.json()["results"]), 0)

        # 4. Connect MCP server, discover tools, and approve tool
        fake_tool = SimpleNamespace(
            name="lookup_inventory",
            description="Check warehouse stock for an item",
            inputSchema={"type": "object", "properties": {"sku": {"type": "string"}}, "required": ["sku"]},
            dict=lambda: {
                "name": "lookup_inventory",
                "description": "Check warehouse stock for an item",
                "inputSchema": {"type": "object", "properties": {"sku": {"type": "string"}}, "required": ["sku"]},
            },
        )
        with patch("api.routers.operon_tools_mcp.MCPClient") as mock_mcp_cls:
            instance = mock_mcp_cls.return_value
            instance.initialize = AsyncMock(return_value=None)
            instance.list_tools = AsyncMock(return_value=[fake_tool])

            mcp_res = self.client.post(
                "/api/v1/mcp/servers/connect",
                headers=headers_a,
                json={
                    "name": "Warehouse MCP",
                    "server_url": "https://mcp.example.com/mcp",
                    "transport_type": "stream",
                    "auth_token": "mcp-secret-token",
                },
            )
            self.assertEqual(mcp_res.status_code, 201, mcp_res.text)
            mcp_server_id = mcp_res.json()["id"]

        servers_a = self.client.get("/api/v1/mcp/servers", headers=headers_a).json()
        self.assertEqual(len(servers_a), 1)
        discovered_tool_id = servers_a[0]["discovered_tools"][0]["id"]
        self.assertFalse(servers_a[0]["discovered_tools"][0]["approved"])

        approve_res = self.client.post(
            f"/api/v1/mcp/servers/{mcp_server_id}/tools/{discovered_tool_id}/approve",
            headers=headers_a,
            json={"approved": True},
        )
        self.assertEqual(approve_res.status_code, 200, approve_res.text)
        self.assertTrue(approve_res.json()["approved"])

        mcp_slug = f"mcp_{mcp_server_id}_lookup_inventory"

        # 5. Create Agent bound to Alice's DB, KB, and MCP tool
        agent_res = self.client.post(
            "/api/v1/agents",
            headers=headers_a,
            json={
                "template_key": "customer_support",
                "name": "Alice Support Agent",
                "description": "Handles enterprise support with external DB and KB",
                "instructions": "Look up customer tier in DB and check SLA KB.",
                "allowed_actions": ["search_knowledge", "query_approved_database", mcp_slug],
                "model_config_settings": {
                    "model": "openai/gpt-oss-120b",
                    "temperature": 0.1,
                    "data_source_ids": [ds_a["id"]],
                    "knowledge_index_ids": [kb_a["id"]],
                },
                "status": "active",
            },
        )
        self.assertEqual(agent_res.status_code, 201, agent_res.text)
        agent_id = agent_res.json()["id"]

        # 6. Add custom tool endpoint to the agent
        custom_tool_res = self.client.post(
            "/api/v1/mcp/tools/custom",
            headers=headers_a,
            json={
                "agent_id": agent_id,
                "name": "Notify Webhook",
                "description": "Send notification to customer webhook",
                "endpoint_url": "https://hooks.example.com/notify",
                "method": "POST",
                "parameters": {"type": "object", "properties": {"event": {"type": "string"}}},
                "auth_header": "X-Api-Key",
                "auth_token": "hook-secret",
            },
        )
        self.assertEqual(custom_tool_res.status_code, 201, custom_tool_res.text)
        custom_tools_list = self.client.get(f"/api/v1/mcp/tools/custom?agent_id={agent_id}", headers=headers_a).json()
        self.assertEqual(len(custom_tools_list), 1)

        # 7. Create Agent API Key
        key_res = self.client.post(
            f"/api/v1/agents/{agent_id}/api-keys",
            headers=headers_a,
            json={"name": "Production Key"},
        )
        self.assertEqual(key_res.status_code, 201, key_res.text)
        raw_api_key = key_res.json()["api_key"]
        self.assertTrue(raw_api_key.startswith("sk_agent_"))

        # 8. Invoke Public Agent API (/v1/run) with API Key & verify model binds & executes:
        #    - query_approved_database against Alice's external SQLite DB
        #    - search_knowledge against Alice's KB
        #    - approved MCP tool
        seen_tools_in_model = []
        call_counter = {"n": 0}

        def fake_groq_create(**kwargs):
            seen_tools_in_model.append([t["function"]["name"] for t in (kwargs.get("tools") or [])])
            call_counter["n"] += 1
            if call_counter["n"] == 1:
                msg = SimpleNamespace(
                    content="",
                    tool_calls=[
                        _FakeToolCall("tc_1", "query_approved_database", {"table": "customers", "filters": {"name": "Alice Corp"}}),
                        _FakeToolCall("tc_2", "search_knowledge", {"query": "SLA enterprise", "top_k": 2}),
                        _FakeToolCall("tc_3", mcp_slug, {"sku": "SKU-42"}),
                    ],
                )
            else:
                # Inspect tool outputs passed back to model!
                tool_msgs = [m for m in kwargs["messages"] if m.get("role") == "tool"]
                self.assertEqual(len(tool_msgs), 3)
                db_out = json.loads(tool_msgs[0]["content"])
                kb_out = json.loads(tool_msgs[1]["content"])
                mcp_out = json.loads(tool_msgs[2]["content"])

                self.assertTrue(db_out["success"], db_out)
                self.assertEqual(db_out["result"]["rows"][0]["name"], "Alice Corp")
                self.assertEqual(db_out["result"]["rows"][0]["tier"], "enterprise")

                self.assertTrue(kb_out["success"], kb_out)
                self.assertEqual(kb_out["result"]["retrieved_count"], 1)
                self.assertIn("15-minute SLA", kb_out["result"]["snippets"][0]["content"])

                self.assertTrue(mcp_out["success"], mcp_out)
                self.assertEqual(mcp_out["result"], [{"text": "in_stock: 12"}])

                msg = SimpleNamespace(
                    content=json.dumps({
                        "text": "Alice Corp is on the enterprise tier with a 15-minute SLA and SKU-42 has 12 in stock.",
                        "actions": [],
                    }),
                    tool_calls=None,
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=msg)],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50, total_tokens=150),
            )

        fake_groq_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_groq_create))
        )

        with (
            patch("services.agent_public_api.get_groq_client", return_value=fake_groq_client),
            patch("services.tool_registry.MCPClient") as mock_runtime_mcp,
        ):
            rt_mcp = mock_runtime_mcp.return_value
            rt_mcp.initialize = AsyncMock(return_value=None)
            rt_mcp.call_tool = AsyncMock(
                return_value=SimpleNamespace(isError=False, content=[{"text": "in_stock: 12"}])
            )

            run_res = self.client.post(
                "/v1/run",
                headers={"Authorization": f"Bearer {raw_api_key}"},
                json={"message": "What is Alice Corp's tier, SLA, and SKU-42 stock?"},
            )
            self.assertEqual(run_res.status_code, 200, run_res.text)
            body = run_res.json()
            self.assertIn("enterprise tier", body["text"])
            self.assertIn("query_approved_database", seen_tools_in_model[0])
            self.assertIn("search_knowledge", seen_tools_in_model[0])
            self.assertIn(mcp_slug, seen_tools_in_model[0])

            # Verify execution steps were persisted for the DB/KB/MCP tool calls
            with get_db_ctx() as db:
                steps = db.query(ExecutionStep).filter(ExecutionStep.run_id == body["run_id"]).all()
                step_names = {s.step_name for s in steps}
                self.assertIn("Tool call: query_approved_database", step_names)
                self.assertIn("Tool call: search_knowledge", step_names)
                self.assertIn(f"Tool call: {mcp_slug}", step_names)

        # 9. Also verify /api/v1/runs/trigger works end-to-end
        with patch("services.llm_provider.get_groq_client", return_value=SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Resolved using DB and KB.", tool_calls=None))]
            )))
        )):
            trig_res = self.client.post(
                "/api/v1/runs/trigger",
                headers=headers_a,
                json={
                    "agent_id": agent_id,
                    "input_payload": {"subject": "SLA check", "body": "Checking enterprise SLA"},
                },
            )
            self.assertEqual(trig_res.status_code, 202, trig_res.text)
            run_id = trig_res.json()["run_id"]
            detail_res = self.client.get(f"/api/v1/runs/{run_id}", headers=headers_a)
            self.assertEqual(detail_res.status_code, 200, detail_res.text)
            self.assertEqual(detail_res.json()["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
