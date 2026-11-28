"""Pedido e conclusão da redefinição de senha."""
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from src.core.config import Settings
from src.core.email import enviar_email
from src.core.security import gerar_hash_senha
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.recuperacao_senha.models import RedefinicaoSenha
from src.modules.sessoes.models import CodigoAutorizacao, SessaoRefresh

LIMITE_PEDIDOS = 3
JANELA_PEDIDOS = timedelta(minutes=15)
MENSAGEM_LINK_INVALIDO = "Link de redefinição inválido ou expirado"


@dataclass(frozen=True)
class LinkRedefinicao:
    email: str
    link: str
    minutos: int


def _resumo(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _agora(db: Session) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def solicitar_redefinicao(db: Session, email: str) -> LinkRedefinicao | None:
    """Cria um link de uso único para a credencial do e-mail.

    Devolve None quando não há o que enviar: e-mail sem credencial ou limite de
    pedidos atingido. A rota responde igual nos dois casos, sem revelar se o
    e-mail existe. Um link novo invalida os anteriores ainda não usados.
    """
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
        )
    )
    if recentes >= LIMITE_PEDIDOS:
        db.rollback()
        return None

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
    destino = credencial.email
    db.commit()
    # O token vai no fragmento (#): o navegador não o envia ao servidor do frontend.
    return LinkRedefinicao(
        email=destino,
        link=f"{config.SENHA_RECUPERACAO_URL}#token={token}",
        minutos=config.SENHA_RECUPERACAO_MINUTOS,
    )


def redefinir_senha(db: Session, token: str, nova_senha: str) -> None:
    """Troca a senha, encerra o link e revoga todas as sessões da conta.

    Os locks seguem a ordem da exclusão de conta e da troca de código PKCE:
    códigos de autorização, credencial e, por fim, os pedidos de redefinição.
    """
    resumo = _resumo(token)
    conta_id = db.scalar(
        select(RedefinicaoSenha.conta_id).where(RedefinicaoSenha.token_hash == resumo)
    )
    if conta_id is None:
        raise HTTPException(400, MENSAGEM_LINK_INVALIDO)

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
        raise HTTPException(400, MENSAGEM_LINK_INVALIDO)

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
        update(SessaoRefresh)
        .where(SessaoRefresh.conta_id == conta_id, SessaoRefresh.revogado_em.is_(None))
        .values(revogado_em=agora)
    )
    db.execute(delete(CodigoAutorizacao).where(CodigoAutorizacao.conta_id == conta_id))
    db.commit()


def enviar_link_por_email(pedido: LinkRedefinicao) -> bool:
    texto = (
        "Recebemos um pedido para redefinir a senha da sua conta.\n\n"
        f"Abra o link abaixo para escolher uma nova senha. Ele vale por {pedido.minutos} minutos "
        "e só pode ser usado uma vez:\n\n"
        f"{pedido.link}\n\n"
        "Se não foi você, ignore este e-mail: sua senha continua a mesma."
    )
    link = escape(pedido.link, quote=True)
    html = f"""<!doctype html>
<html lang="pt-BR">
<body style="margin:0;padding:24px;background:#f7f6f5;font-family:Arial,Helvetica,sans-serif;color:#1f1b1b">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">
    <table role="presentation" width="480" cellpadding="0" cellspacing="0"
      style="max-width:480px;background:#ffffff;border:1px solid #e8e4e2;border-radius:14px">
      <tr><td style="padding:28px 28px 8px;font-size:21px;font-weight:700">Redefina sua senha</td></tr>
      <tr><td style="padding:0 28px 20px;font-size:15px;line-height:1.5">
        Recebemos um pedido para redefinir a senha da sua conta. O link vale por {pedido.minutos} minutos
        e só pode ser usado uma vez.
      </td></tr>
      <tr><td style="padding:0 28px 24px">
        <a href="{link}" style="display:inline-block;background:#e8202f;color:#ffffff;text-decoration:none;font-weight:700;padding:12px 24px;border-radius:999px">Escolher nova senha</a>
      </td></tr>
      <tr><td style="padding:0 28px 28px;font-size:13px;line-height:1.5;color:#6f6866">
        Se não foi você, ignore este e-mail: sua senha continua a mesma.<br>
        Se o botão não abrir, copie este endereço no navegador:<br>
        <span style="word-break:break-all">{link}</span>
      </td></tr>
    </table>
  </td></tr></table>
</body>
</html>"""
    return enviar_email(pedido.email, "Redefinição de senha", texto, html)
