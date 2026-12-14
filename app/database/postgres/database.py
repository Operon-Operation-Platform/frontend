from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from database.postgres.config import settings, resolve_postgres_url


SQLALCHEMY_DATABASE_URL = resolve_postgres_url(settings.DATABASE_URL)

engine_kwargs = {}
if SQLALCHEMY_DATABASE_URL.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(SQLALCHEMY_DATABASE_URL, **engine_kwargs)

SessionLocal = sessionmaker(bind=engine, autoflush=False)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_database_schema() -> None:
    """Create missing tables and add the durable builder request column on existing installs."""
    from database.postgres import models  # noqa: F401 - register ORM tables with Base

    Base.metadata.create_all(bind=engine)
    if "agent_builder_sessions" in inspect(engine).get_table_names():
        columns = {column["name"] for column in inspect(engine).get_columns("agent_builder_sessions")}
        if "builder_input" not in columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE agent_builder_sessions ADD COLUMN builder_input JSON"))


@contextmanager
def get_db_ctx():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
