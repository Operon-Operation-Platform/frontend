"""Add agent API keys, conversations, and usage records."""

from typing import Sequence, Union

from alembic import op

from database.postgres.database import Base
from database.postgres import models  # noqa: F401 - register ORM tables with Base


revision: str = "7f9a231c5b41"
down_revision: Union[str, Sequence[str], None] = "6d2f0c11b8a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    op.drop_table("agent_api_usage")
    op.drop_table("agent_conversation_messages")
    op.drop_table("agent_api_keys")
