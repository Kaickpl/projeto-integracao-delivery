"""Solicitação, envio e consumo de links de redefinição de senha."""
import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.core.config import Settings
from src.core.database import obter_fabrica_sessoes
from src.core.email import enviar_email
from src.core.security import gerar_hash_senha
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.recuperacao_senha.models import RedefinicaoSenha
from src.modules.sessoes.models import CodigoAutorizacao, SessaoRefresh, SessaoSSO

LIMITE_PEDIDOS = 5
JANELA_PEDIDOS = timedelta(minutes=15)
PRAZO_ENVIO = timedelta(minutes=1)
MENSAGEM_PEDIDO_INVALIDO = "Pedido de troca de senha inválido ou expirado"


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LinkRedefinicao:
    id: UUID
    conta_id: UUID
    email: str = field(repr=False)
    url: str = field(repr=False)
    minutos: int


def _resumo(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _agora(db: Session) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def solicitar_redefinicao(db: Session, email: str) -> LinkRedefinicao | None:
    """Reserva uma vaga antes de enviar. O token fica inutilizável até o SMTP aceitar."""
    config = Settings()
    credencial = RepositorioCredenciais(db).buscar_por_email(email, bloquear=True)
    if credencial is None:
        db.rollback()
        return None

    agora = _agora(db)
    recentes = db.scalar(
        select(func.count())
        .select_from(RedefinicaoSenha)
        .where(
            RedefinicaoSenha.conta_id == credencial.conta_id,
            RedefinicaoSenha.criado_em > agora - JANELA_PEDIDOS,
            or_(
                RedefinicaoSenha.enviado_em.is_not(None),
                RedefinicaoSenha.criado_em > agora - PRAZO_ENVIO,
            ),
        )
    )
    if recentes >= LIMITE_PEDIDOS:
        db.rollback()
        return None

    token = secrets.token_urlsafe(32)
    pedido = LinkRedefinicao(
        id=uuid4(),
        conta_id=credencial.conta_id,
        email=credencial.email,
        url=f"{config.SENHA_RECUPERACAO_URL}#token={token}",
        minutos=config.SENHA_RECUPERACAO_MINUTOS,
    )
    db.add(
        RedefinicaoSenha(
            id=pedido.id,
            conta_id=pedido.conta_id,
            token_hash=_resumo(token),
            criado_em=agora,
            expira_em=agora + timedelta(minutes=pedido.minutos),
        )
    )
    db.commit()
    return pedido


def enviar_link_por_email(pedido: LinkRedefinicao) -> None:
    """Executa em segundo plano com uma sessão própria e sem locks durante o SMTP."""
    try:
        with obter_fabrica_sessoes()() as db:
            # Evita disparar uma tarefa que já perdeu a reserva enquanto aguardava.
            agora = _agora(db)
            ativo = db.scalar(
                select(RedefinicaoSenha.id).where(
                    RedefinicaoSenha.id == pedido.id,
                    RedefinicaoSenha.enviado_em.is_(None),
                    RedefinicaoSenha.criado_em > agora - PRAZO_ENVIO,
                    RedefinicaoSenha.expira_em > agora,
                )
            )
        if ativo is None:
            return

        texto = (
            "Abra este link para escolher uma nova senha. "
            f"Ele vale por até {pedido.minutos} minutos e só pode ser usado uma vez.\n\n"
            f"{pedido.url}\n\n"
            "Se você não pediu a redefinição, pode ignorar esta mensagem."
        )
        enviado = enviar_email(pedido.email, "Redefinição de senha", texto)
        with obter_fabrica_sessoes()() as db:
            _registrar_envio(db, pedido, enviado)
    except SQLAlchemyError:
        logger.error("Falha ao persistir o envio da recuperação de senha")


def _registrar_envio(db: Session, pedido: LinkRedefinicao, enviado: bool) -> None:
    # Serializa confirmações, novas reservas e redefinições de uma mesma conta.
    if RepositorioCredenciais(db).buscar_por_conta_id(pedido.conta_id, bloquear=True) is None:
        return
    registro = db.get(RedefinicaoSenha, pedido.id)
    if registro is None or registro.enviado_em is not None:
        return
    if not enviado:
        db.delete(registro)
        db.commit()
        return

    agora = _agora(db)
    registro.enviado_em = agora
    if registro.expira_em <= agora or registro.criado_em <= agora - PRAZO_ENVIO:
        # Conta o envio aceito no limite, preservando a invalidação do link.
        registro.expira_em = min(registro.expira_em, agora)
        db.commit()
        return
    db.execute(
        update(RedefinicaoSenha)
        .where(
            RedefinicaoSenha.conta_id == pedido.conta_id,
            tuple_(RedefinicaoSenha.criado_em, RedefinicaoSenha.id)
            < (registro.criado_em, registro.id),
            RedefinicaoSenha.usado_em.is_(None),
            RedefinicaoSenha.expira_em > agora,
        )
        .values(expira_em=agora)
    )
    db.commit()


def redefinir_senha(db: Session, token: str, nova_senha: str) -> None:
    """Troca a senha, encerra o pedido e revoga todas as sessões da conta.

    Os locks seguem a ordem da exclusão de conta e da troca de código PKCE:
    códigos de autorização, credencial e, por fim, os pedidos de redefinição.
    """
    resumo = _resumo(token)
    conta_id = db.scalar(
        select(RedefinicaoSenha.conta_id).where(RedefinicaoSenha.token_hash == resumo)
    )
    if conta_id is None:
        raise HTTPException(400, MENSAGEM_PEDIDO_INVALIDO)

    db.scalars(
        select(CodigoAutorizacao.id)
        .where(CodigoAutorizacao.conta_id == conta_id)
        .with_for_update()
    ).all()
    credencial = RepositorioCredenciais(db).buscar_por_conta_id(conta_id, bloquear=True)
    registro = db.scalar(
        select(RedefinicaoSenha)
        .where(RedefinicaoSenha.token_hash == resumo)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    agora = _agora(db)
    if (
        credencial is None
        or registro is None
        or registro.enviado_em is None
        or registro.usado_em is not None
        or registro.expira_em <= agora
    ):
        db.rollback()
        raise HTTPException(400, MENSAGEM_PEDIDO_INVALIDO)

    credencial.senha_hash = gerar_hash_senha(nova_senha)
    credencial.falhas_login = []
    credencial.login_bloqueado_ate = None
    registro.usado_em = agora
    db.execute(
        update(RedefinicaoSenha)
        .where(
            RedefinicaoSenha.conta_id == conta_id,
            RedefinicaoSenha.id != registro.id,
            RedefinicaoSenha.usado_em.is_(None),
            RedefinicaoSenha.expira_em > agora,
        )
        .values(expira_em=agora)
    )
    db.execute(
        update(SessaoSSO)
        .where(SessaoSSO.conta_id == conta_id, SessaoSSO.revogado_em.is_(None))
        .values(revogado_em=agora)
    )
    db.execute(
        update(SessaoRefresh)
        .where(SessaoRefresh.conta_id == conta_id, SessaoRefresh.revogado_em.is_(None))
        .values(revogado_em=agora)
    )
    db.execute(delete(CodigoAutorizacao).where(CodigoAutorizacao.conta_id == conta_id))
    db.commit()
