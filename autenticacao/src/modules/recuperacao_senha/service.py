"""Troca de senha simplificada: e-mail cadastrado e nova senha, sem envio de e-mail."""
import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from src.core.config import Settings
from src.core.security import gerar_hash_senha
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.recuperacao_senha.models import RedefinicaoSenha
from src.modules.sessoes.models import CodigoAutorizacao, SessaoRefresh, SessaoSSO

LIMITE_PEDIDOS = 5
JANELA_PEDIDOS = timedelta(minutes=15)
MENSAGEM_SEM_CONTA = "Não há conta com este e-mail"
MENSAGEM_MUITOS_PEDIDOS = "Muitos pedidos de troca de senha. Tente de novo em alguns minutos."
MENSAGEM_PEDIDO_INVALIDO = "Pedido de troca de senha inválido ou expirado"


def _resumo(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _agora(db: Session) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def solicitar_redefinicao(db: Session, email: str) -> str:
    """Devolve um token de uso único para trocar a senha da conta do e-mail.

    Versão simplificada para o projeto da disciplina: não há envio de e-mail, e
    quem informa um e-mail cadastrado já recebe o token. E-mail sem credencial
    recebe 404; mais de LIMITE_PEDIDOS pedidos em JANELA_PEDIDOS, 429. Um token
    novo invalida os anteriores ainda não usados.
    """
    config = Settings()
    credencial = RepositorioCredenciais(db).buscar_por_email(email, bloquear=True)
    if credencial is None:
        db.rollback()
        raise HTTPException(404, MENSAGEM_SEM_CONTA)

    agora = _agora(db)
    recentes = db.scalar(
        select(func.count())
        .select_from(RedefinicaoSenha)
        .where(
            RedefinicaoSenha.conta_id == credencial.conta_id,
            RedefinicaoSenha.criado_em > agora - JANELA_PEDIDOS,
        )
    )
    if recentes >= LIMITE_PEDIDOS:
        db.rollback()
        raise HTTPException(429, MENSAGEM_MUITOS_PEDIDOS)

    db.execute(
        update(RedefinicaoSenha)
        .where(
            RedefinicaoSenha.conta_id == credencial.conta_id,
            RedefinicaoSenha.usado_em.is_(None),
            RedefinicaoSenha.expira_em > agora,
        )
        .values(expira_em=agora)
    )
    token = secrets.token_urlsafe(32)
    db.add(
        RedefinicaoSenha(
            id=uuid4(),
            conta_id=credencial.conta_id,
            token_hash=_resumo(token),
            criado_em=agora,
            expira_em=agora + timedelta(minutes=config.SENHA_RECUPERACAO_MINUTOS),
        )
    )
    db.commit()
    return token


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
