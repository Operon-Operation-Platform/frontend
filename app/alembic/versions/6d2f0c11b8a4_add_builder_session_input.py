"""Persist agent builder input for background generation and recovery."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "6d2f0c11b8a4"
down_revision: Union[str, Sequence[str], None] = "41a87b92f091"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("agent_builder_sessions")}
    if "builder_input" not in columns:
        op.add_column("agent_builder_sessions", sa.Column("builder_input", sa.JSON(), nullable=True))


def downgrade() -> None:
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("agent_builder_sessions")}
    if "builder_input" in columns:
        op.drop_column("agent_builder_sessions", "builder_input")
