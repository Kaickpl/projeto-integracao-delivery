from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from src.core.database import Base, SCHEMA_AUTENTICACAO


class RedefinicaoSenha(Base):
    """Pedido de redefinição de senha. Guarda só o hash do token enviado por e-mail."""

    __tablename__ = "redefinicoes_senha"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    conta_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(f"{SCHEMA_AUTENTICACAO}.credenciais.conta_id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    criado_em: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    enviado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_redefinicoes_senha_conta", "conta_id", "criado_em"),)
