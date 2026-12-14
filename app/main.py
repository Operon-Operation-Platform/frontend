from contextlib import asynccontextmanager
import asyncio
import logging
import os
from pathlib import Path
import shlex
import subprocess
import sys
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis, ConnectionPool
try:
    from arq import create_pool
    from arq.connections import RedisSettings
except ImportError:
    create_pool = None
    class RedisSettings:
        @classmethod
        def from_dsn(cls, dsn):
            return cls()

try:
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
except ImportError:
    AsyncPostgresSaver = None
    JsonPlusSerializer = None

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from database.postgres.config import (
    settings,
    resolve_postgres_url,
    resolve_redis_url,
)
from api.background_tasks.drift_detection import node_drift_alert
from agents.graph import initialize_graph
from cache import configure_redis

scheduler = AsyncIOScheduler()
logger = logging.getLogger("operon.api")


def _build_arq_settings() -> RedisSettings:
    """Create a resilient ARQ Redis config for local and Docker runs."""
    arq_settings = RedisSettings.from_dsn(resolve_redis_url(settings.REDIS_URL))
    arq_settings.conn_timeout = 5
    arq_settings.conn_retries = 10
    arq_settings.conn_retry_delay = 2
    arq_settings.retry_on_timeout = True
    arq_settings.max_connections = 20
    return arq_settings


def _start_arq_worker_process() -> subprocess.Popen[bytes] | None:
    """Launch the ARQ worker as a sibling process for local FastAPI runs."""
    if not settings.ARQ_AUTOSTART_WORKER:
        return None

    if os.environ.get(settings.ARQ_WORKER_BOOT_ENV) == "1":
        return None

    env = os.environ.copy()
    env[settings.ARQ_WORKER_BOOT_ENV] = "1"

    command = shlex.split(settings.ARQ_WORKER_COMMAND)
    if command[:2] == ["python", "-m"]:
        command[0] = sys.executable
    elif command and command[0] == "python":
        command[0] = sys.executable

    return subprocess.Popen(
        command,
        env=env,
        cwd=str(Path(__file__).resolve().parent),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis_client = None
    pool = None
    arq_redis = None
    checkpointer_context = None
    redis_startup_task = None
    database_startup_task = None
    app.state.arq_redis = None
    app.state.arq_worker_process = None

    async def initialize_redis_services():
        nonlocal redis_client, pool, arq_redis
        try:
            pool = ConnectionPool.from_url(
                settings.REDIS_URL,
                decode_responses=True,
                socket_timeout=5.0,
                socket_connect_timeout=5.0,
                socket_keepalive=True,
                health_check_interval=30,
                retry_on_timeout=True,
            )
            redis_client = Redis(connection_pool=pool)
            await redis_client.ping()
            configure_redis(redis_client)
            arq_redis = await create_pool(_build_arq_settings())
            app.state.arq_redis = arq_redis
            app.state.arq_worker_process = _start_arq_worker_process()
        except Exception:
            logger.exception("Redis/ARQ initialization failed; durable background jobs are unavailable.")
            redis_client = None
            pool = None
            arq_redis = None

    redis_startup_task = asyncio.create_task(initialize_redis_services())
    app.state.redis_startup_task = redis_startup_task

    async def initialize_database_services():
        nonlocal checkpointer_context
        try:
            sanitized_db_url = resolve_postgres_url(
                settings.DATABASE_URL
            ).replace(
                "postgresql+psycopg://",
                "postgresql://",
            )

            if sanitized_db_url.startswith("postgresql"):
                checkpointer_context = AsyncPostgresSaver.from_conn_string(
                    sanitized_db_url,
                    serde=JsonPlusSerializer(
                        allowed_msgpack_modules=[
                            ("agents.state", "RagState"),
                            ("agents.state", "EvaluationResult"),
                            ("agents.state", "AIDraftResolution"),
                            ("agents.state", "HumanReviewPayload"),
                            ("agents.state", "GraphState"),
                            ("agents.state", "ApprovalDecision"),
                            ("agents.state", "UserTicketResponse"),
                            ("app.agents.state", "RagState"),
                            ("app.agents.state", "EvaluationResult"),
                            ("app.agents.state", "AIDraftResolution"),
                            ("app.agents.state", "HumanReviewPayload"),
                            ("app.agents.state", "GraphState"),
                            ("app.agents.state", "ApprovalDecision"),
                            ("app.agents.state", "UserTicketResponse"),
                        ]
                    ),
                )
                checkpointer = await checkpointer_context.__aenter__()
                await checkpointer.setup()
                initialize_graph(checkpointer)

                scheduler.add_job(
                    node_drift_alert,
                    trigger=IntervalTrigger(days=7),
                    id="daily_drift_check",
                    replace_existing=True,
                )
                scheduler.start()
        except Exception:
            checkpointer_context = None

    # Non-blocking async background task so Render port detection passes instantly
    database_startup_task = asyncio.create_task(initialize_database_services())

    try:
        yield
    finally:
        if redis_startup_task is not None and not redis_startup_task.done():
            redis_startup_task.cancel()
            await asyncio.gather(redis_startup_task, return_exceptions=True)
        if database_startup_task is not None and not database_startup_task.done():
            database_startup_task.cancel()
            await asyncio.gather(
                database_startup_task, return_exceptions=True
            )
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if checkpointer_context is not None:
            await checkpointer_context.__aexit__(None, None, None)
        if arq_redis is not None:
            await arq_redis.aclose()
        arq_worker_process = getattr(app.state, "arq_worker_process", None)
        if arq_worker_process is not None and arq_worker_process.poll() is None:
            arq_worker_process.terminate()
            try:
                arq_worker_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                arq_worker_process.kill()
        if redis_client is not None:
            await redis_client.aclose()
        if pool is not None:
            await pool.aclose()


app = FastAPI(lifespan=lifespan)


@app.get("/")
def health_check():
    return {"status": "ok"}

# CORS Configuration
frontend_host = os.environ.get("FRONTEND_HOST", "").strip().rstrip("/")
if frontend_host and not frontend_host.startswith(("http://", "https://")):
    frontend_host = f"https://{frontend_host}"

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin for origin in [
        "https://ai-incident-response-customer-suppo.vercel.app",
        "https://operon-operation-platform.github.io",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        frontend_host,
    ] if origin],
    allow_origin_regex=r"https://[a-z0-9-]+\.vercel\.app|https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Operon API routes
from api.routers import (
    operon_auth,
    operon_agents,
    operon_integrations,
    operon_datasources,
    operon_tools_mcp,
    operon_runs,
    operon_approvals,
    operon_platform_admin,
    operon_evaluations,
    public_agent_api,
)
from database.postgres.database import ensure_database_schema

try:
    ensure_database_schema()
except Exception:
    pass

app.include_router(operon_auth.router)
app.include_router(operon_agents.router)
app.include_router(operon_integrations.router)
app.include_router(operon_datasources.router)
app.include_router(operon_tools_mcp.router)
app.include_router(operon_runs.router)
app.include_router(operon_approvals.router)
app.include_router(operon_platform_admin.router)
app.include_router(operon_evaluations.router)
app.include_router(public_agent_api.router)

