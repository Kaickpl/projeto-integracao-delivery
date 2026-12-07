"""Cria os pedidos de redefinição de senha.

Revision ID: d7e1f3a9c482
Revises: b2d4c6e8f109
"""
import sqlalchemy as sa
from alembic import op

revision = "d7e1f3a9c482"
down_revision = "b2d4c6e8f109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "redefinicoes_senha",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conta_id",
            sa.Uuid(),
            sa.ForeignKey("autenticacao.credenciais.conta_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expira_em", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usado_em", sa.DateTime(timezone=True)),
        schema="autenticacao",
    )
    op.create_index(
        "ix_redefinicoes_senha_conta",
        "redefinicoes_senha",
        ["conta_id", "criado_em"],
        schema="autenticacao",
    )


def downgrade() -> None:
    op.drop_index("ix_redefinicoes_senha_conta", table_name="redefinicoes_senha", schema="autenticacao")
    op.drop_table("redefinicoes_senha", schema="autenticacao")
