"""ticket idempotency keys

A client that lost the response to "create ticket" can retry with the same Idempotency-Key.
The UNIQUE constraint makes sure only one of those requests creates a ticket.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'ticket_idempotency_keys',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('workspace_id', sa.Uuid(), nullable=False),
        sa.Column('actor_user_id', sa.Uuid(), nullable=False),
        sa.Column('key', sa.String(length=100), nullable=False),
        sa.Column('request_hash', sa.String(length=64), nullable=False),
        sa.Column('response', postgresql.JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ['workspace_id'], ['workspaces.id'],
            name=op.f('fk_ticket_idempotency_keys_workspace_id_workspaces'), ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['actor_user_id'], ['users.id'],
            name=op.f('fk_ticket_idempotency_keys_actor_user_id_users'), ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_idempotency_keys')),
        sa.UniqueConstraint('workspace_id', 'actor_user_id', 'key', name='uq_ticket_idempotency_key'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('ticket_idempotency_keys')
