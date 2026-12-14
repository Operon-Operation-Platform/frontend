"""
Operon External Database Connectivity Service
Provides safe, tenant-isolated, read-only connectivity to customer-configured
external databases (PostgreSQL, MySQL, SQLite) with credential decryption,
schema inspection, and parameterized query execution.
"""

import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from services.secret_vault import decrypt_credentials

logger = logging.getLogger("operon.external_db")

_IDENTIFIER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_FORBIDDEN_SQL_RE = re.compile(
    r"\b(drop|delete|update|insert|alter|truncate|create|grant|revoke|exec|execute)\b",
    re.IGNORECASE,
)


def normalize_connection_uri(source_type: str, connection_uri: str) -> str:
    """Normalize a user-supplied database URI for SQLAlchemy."""
    uri = (connection_uri or "").strip()
    if not uri:
        raise ValueError("Connection URI is required.")

    st = (source_type or "").strip().lower()
    if st in {"postgres", "postgresql", "pgvector"}:
        if uri.startswith("postgres://"):
            uri = "postgresql+psycopg://" + uri[len("postgres://"):]
        elif uri.startswith("postgresql://"):
            uri = "postgresql+psycopg://" + uri[len("postgresql://"):]
        elif not uri.startswith("postgresql+"):
            raise ValueError("PostgreSQL connection URI must start with postgresql:// or postgres://")
        return uri

    if st == "mysql":
        if uri.startswith("mysql://"):
            uri = "mysql+pymysql://" + uri[len("mysql://"):]
        elif not uri.startswith("mysql+"):
            raise ValueError("MySQL connection URI must start with mysql://")
        return uri

    if st == "sqlite":
        if not uri.startswith("sqlite://"):
            raise ValueError("SQLite connection URI must start with sqlite:///")
        return uri

    raise ValueError(
        f"Direct SQL connectivity is not supported for source type '{source_type}'. "
        "Supported SQL types: postgres, mysql, sqlite."
    )


def redact_connection_uri(connection_uri: str) -> str:
    """Return a safe display string without exposing credentials."""
    if not connection_uri:
        return ""
    try:
        parsed = urlsplit(connection_uri)
        if parsed.scheme == "sqlite":
            return f"sqlite://{parsed.path}"
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        db_name = parsed.path or ""
        return f"{parsed.scheme}://{host}{port}{db_name}"
    except Exception:
        return "***"


def decrypt_connection_uri(connection_ref: Optional[str]) -> Optional[str]:
    """Decrypt stored connection_ref back into a connection URI."""
    if not connection_ref:
        return None
    if connection_ref.startswith("gAAAA"):
        creds = decrypt_credentials(connection_ref)
        return creds.get("connection_uri")
    return connection_ref


def _create_external_engine(source_type: str, connection_uri: str) -> Engine:
    normalized = normalize_connection_uri(source_type, connection_uri)
    connect_args: Dict[str, Any] = {}
    st = (source_type or "").strip().lower()
    if st in {"postgres", "postgresql", "pgvector"}:
        connect_args["connect_timeout"] = 5
    elif st == "mysql":
        connect_args["connect_timeout"] = 5
    elif st == "sqlite":
        connect_args["check_same_thread"] = False

    try:
        return create_engine(normalized, connect_args=connect_args, pool_pre_ping=True)
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            f"Database driver for '{source_type}' is not installed on this server ({exc.name})."
        ) from exc


def test_external_database(
    *,
    source_type: str,
    connection_uri: str,
    allowlisted_schemas: Optional[List[str]] = None,
    allowlisted_tables: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Test connectivity to an external database and discover available tables."""
    if not connection_uri or not connection_uri.strip():
        return {
            "success": False,
            "source_type": source_type,
            "discovered_tables": [],
            "status": "MISSING_URI",
            "message": "Provide a connection URI to test external database connectivity.",
        }

    engine: Optional[Engine] = None
    try:
        engine = _create_external_engine(source_type, connection_uri)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

        inspector = inspect(engine)
        discovered: List[str] = []
        schemas = [s for s in (allowlisted_schemas or []) if s]
        st = (source_type or "").strip().lower()

        if st == "sqlite" or not schemas:
            discovered = sorted(inspector.get_table_names())
        else:
            for schema in schemas:
                try:
                    tables = inspector.get_table_names(schema=schema)
                    for t in tables:
                        discovered.append(t if schema == "public" else f"{schema}.{t}")
                except Exception:
                    continue
            if not discovered:
                discovered = sorted(inspector.get_table_names())

        missing_allowlisted = [
            t for t in (allowlisted_tables or [])
            if t and t not in discovered and t.split(".")[-1] not in discovered
        ]
        if missing_allowlisted:
            return {
                "success": True,
                "source_type": source_type,
                "discovered_tables": discovered,
                "status": "CONNECTED_WITH_WARNINGS",
                "message": (
                    f"Connected successfully ({len(discovered)} tables found), "
                    f"but allowlisted table(s) not found: {', '.join(missing_allowlisted)}."
                ),
            }

        return {
            "success": True,
            "source_type": source_type,
            "discovered_tables": discovered,
            "status": "CONNECTED",
            "message": f"Connected successfully. Discovered {len(discovered)} table(s).",
        }
    except Exception as exc:
        logger.warning("External DB test failed for %s: %s", source_type, exc)
        return {
            "success": False,
            "source_type": source_type,
            "discovered_tables": [],
            "status": "ERROR",
            "message": f"Connection failed: {exc}",
        }
    finally:
        if engine is not None:
            engine.dispose()


def _validate_identifier(name: str, label: str = "identifier") -> str:
    clean = (name or "").strip()
    if not clean or _FORBIDDEN_SQL_RE.search(clean) or not _IDENTIFIER_RE.match(clean):
        raise ValueError(f"Unsafe or invalid {label}: '{name}'")
    return clean


def query_external_database(
    *,
    source_type: str,
    connection_ref: str,
    schema_config: Optional[Dict[str, Any]],
    table: str,
    filters: Optional[Dict[str, Any]] = None,
    limit: int = 10,
) -> Dict[str, Any]:
    """Execute a safe, read-only parameterized SELECT query on an allowlisted table."""
    connection_uri = decrypt_connection_uri(connection_ref)
    if not connection_uri:
        raise RuntimeError("No encrypted connection URI is configured for this data source.")

    clean_table = _validate_identifier(table, "table name")
    cfg = schema_config or {}
    allowlisted_tables = [t.strip() for t in (cfg.get("allowlisted_tables") or []) if isinstance(t, str) and t.strip()]
    if allowlisted_tables and clean_table not in allowlisted_tables:
        raise ValueError(
            f"Table '{clean_table}' is not in this data source's allowlisted tables: {allowlisted_tables}"
        )

    bounded_limit = max(1, min(int(limit or 10), 50))
    engine: Optional[Engine] = None
    try:
        engine = _create_external_engine(source_type, connection_uri)
        inspector = inspect(engine)

        # Verify table exists in the target database and inspect valid columns
        available_tables = inspector.get_table_names()
        target_schema: Optional[str] = None
        if clean_table not in available_tables:
            for schema in cfg.get("allowlisted_schemas") or []:
                try:
                    if clean_table in inspector.get_table_names(schema=schema):
                        target_schema = schema
                        break
                except Exception:
                    continue
            if target_schema is None:
                raise ValueError(f"Table '{clean_table}' does not exist in the connected database.")

        columns_info = inspector.get_columns(clean_table, schema=target_schema)
        valid_columns = {col["name"] for col in columns_info}

        where_clauses: List[str] = []
        bind_params: Dict[str, Any] = {"_limit": bounded_limit}
        for idx, (col_name, col_val) in enumerate((filters or {}).items()):
            clean_col = _validate_identifier(str(col_name), "column name")
            if valid_columns and clean_col not in valid_columns:
                raise ValueError(f"Column '{clean_col}' does not exist on table '{clean_table}'.")
            param_key = f"p_{idx}"
            if col_val is None:
                where_clauses.append(f'"{clean_col}" IS NULL')
            else:
                where_clauses.append(f'"{clean_col}" = :{param_key}')
                bind_params[param_key] = col_val

        qualified_table = f'"{_validate_identifier(target_schema, "schema")}"."{clean_table}"' if target_schema else f'"{clean_table}"'
        sql = f"SELECT * FROM {qualified_table}"
        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)
        sql += " LIMIT :_limit"

        with engine.connect() as conn:
            result = conn.execute(text(sql), bind_params)
            rows = [dict(row._mapping) for row in result]

        return {
            "table": clean_table,
            "row_count": len(rows),
            "rows": rows,
        }
    finally:
        if engine is not None:
            engine.dispose()
