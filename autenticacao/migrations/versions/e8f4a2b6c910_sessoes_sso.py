"""Adiciona sessão de navegador compartilhada por OAuth."""
import sqlalchemy as sa
from alembic import op

revision = "e8f4a2b6c910"
down_revision = "d7e1f3a9c482"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sessoes_sso",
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
        sa.Column("ultimo_uso_em", sa.DateTime(timezone=True)),
        sa.Column("revogado_em", sa.DateTime(timezone=True)),
        schema="autenticacao",
    )
    op.create_index(
        "ix_sessoes_sso_conta", "sessoes_sso", ["conta_id"], schema="autenticacao"
    )
    op.add_column(
        "sessoes_refresh",
        sa.Column(
            "sso_sessao_id",
            sa.Uuid(),
            sa.ForeignKey("autenticacao.sessoes_sso.id", ondelete="CASCADE"),
            nullable=True,
        ),
        schema="autenticacao",
    )
    op.add_column(
        "codigos_autorizacao",
        sa.Column(
            "sso_sessao_id",
            sa.Uuid(),
            sa.ForeignKey("autenticacao.sessoes_sso.id", ondelete="CASCADE"),
            nullable=True,
        ),
        schema="autenticacao",
    )
    op.create_index(
        "ix_sessoes_refresh_sso",
        "sessoes_refresh",
        ["sso_sessao_id"],
        schema="autenticacao",
    )


def downgrade() -> None:
    op.drop_index("ix_sessoes_refresh_sso", table_name="sessoes_refresh", schema="autenticacao")
    op.drop_column("codigos_autorizacao", "sso_sessao_id", schema="autenticacao")
    op.drop_column("sessoes_refresh", "sso_sessao_id", schema="autenticacao")
    op.drop_index("ix_sessoes_sso_conta", table_name="sessoes_sso", schema="autenticacao")
    op.drop_table("sessoes_sso", schema="autenticacao")
