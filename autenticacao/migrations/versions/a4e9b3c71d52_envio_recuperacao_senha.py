"""Registra o envio do link e expira tokens do contrato antigo."""
import sqlalchemy as sa
from alembic import op

revision = "a4e9b3c71d52"
down_revision = "e8f4a2b6c910"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "redefinicoes_senha",
        sa.Column("enviado_em", sa.DateTime(timezone=True)),
        schema="autenticacao",
    )
    op.execute(
        """
        UPDATE autenticacao.redefinicoes_senha
        SET enviado_em = criado_em, expira_em = LEAST(expira_em, statement_timestamp())
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE autenticacao.redefinicoes_senha
        SET expira_em = LEAST(expira_em, statement_timestamp())
        """
    )
    op.drop_column("redefinicoes_senha", "enviado_em", schema="autenticacao")
