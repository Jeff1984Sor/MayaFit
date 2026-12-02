"""TotalPass check-in (Access Control): ambiente das chaves, registro do webhook e aluno do evento.

Só adiciona colunas (compatível com a versão anterior).

Revision ID: 0160_totalpass_checkin
Revises: 0150_nfse
"""

import sqlalchemy as sa

import app.core.db
from alembic import op

revision = "0160_totalpass_checkin"
down_revision = "0150_nfse"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("totalpass_config") as batch:
        batch.add_column(sa.Column("ambiente", sa.String(length=10), server_default="producao", nullable=False))
        batch.add_column(sa.Column("webhook_registrado_em", app.core.db.UtcDateTime(timezone=True), nullable=True))
    with op.batch_alter_table("totalpass_evento") as batch:
        batch.add_column(sa.Column("aluno_id", sa.Integer(), nullable=True))
        batch.create_index(batch.f("ix_totalpass_evento_aluno_id"), ["aluno_id"], unique=False)
        batch.create_foreign_key(batch.f("fk_totalpass_evento_aluno_id_aluno"), "aluno", ["aluno_id"], ["id"],
                                 ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("totalpass_evento") as batch:
        batch.drop_constraint(batch.f("fk_totalpass_evento_aluno_id_aluno"), type_="foreignkey")
        batch.drop_index(batch.f("ix_totalpass_evento_aluno_id"))
        batch.drop_column("aluno_id")
    with op.batch_alter_table("totalpass_config") as batch:
        batch.drop_column("webhook_registrado_em")
        batch.drop_column("ambiente")
