"""Recuperação de senha contra o PostgreSQL local descartável (TEST_DATABASE_URL)."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from src.core.security import verificar_senha
from src.main import app
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.oauth import service as oauth_service
from src.modules.recuperacao_senha import service
from src.modules.recuperacao_senha.models import RedefinicaoSenha
from src.modules.sessoes.models import SessaoRefresh
from tests.test_credenciais_postgres import banco_migrado  # noqa: F401  (fixture do banco)


@pytest.fixture
def cliente_e_envios(monkeypatch):
    enviados = []
    monkeypatch.setattr(service, "enviar_link_por_email", enviados.append)
    with TestClient(app) as cliente:
        yield cliente, enviados


def _nova_conta(fabrica, senha="Senha-original-1"):
    conta_id = uuid4()
    email = f"{uuid4().hex}@example.com"
    with fabrica.begin() as sessao:
        credencial = RepositorioCredenciais(sessao).criar(conta_id, email, senha)
        credencial.falhas_login = [datetime.now(timezone.utc)]
        credencial.login_bloqueado_ate = datetime.now(timezone.utc) + timedelta(minutes=10)
        sessao.add(
            SessaoRefresh(
                id=uuid4(),
                sessao_id=uuid4(),
                conta_id=conta_id,
                token_hash=uuid4().hex * 2,
                client_id="delivery-app",
                audiencia="delivery-api",
                expira_em=datetime.now(timezone.utc) + timedelta(days=7),
            )
        )
    return conta_id, email


def _token(link: str) -> str:
    return link.split("#token=", 1)[1]


def test_link_redefine_senha_uma_vez_e_revoga_sessoes(banco_migrado, cliente_e_envios):  # noqa: F811
    _, fabrica, _ = banco_migrado
    cliente, enviados = cliente_e_envios
    conta_id, email = _nova_conta(fabrica)

    resposta = cliente.post("/v1/senha/esqueci", json={"email": email.upper()})
    assert resposta.status_code == 202
    assert len(enviados) == 1 and enviados[0].email == email
    token = _token(enviados[0].link)
    assert enviados[0].link.startswith("http://localhost:3000/redefinir-senha#token=")
    with fabrica() as sessao:
        registro = sessao.scalar(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id))
        assert registro.token_hash != token and len(registro.token_hash) == 64
        assert timedelta(minutes=29) < registro.expira_em - registro.criado_em <= timedelta(minutes=30)

    assert cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"}).status_code == 204
    reuso = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-3"})
    assert reuso.status_code == 400
    assert reuso.json() == {"detail": service.MENSAGEM_LINK_INVALIDO}

    with fabrica() as sessao:
        credencial = RepositorioCredenciais(sessao).buscar_por_conta_id(conta_id)
        assert verificar_senha("Senha-nova-2", credencial.senha_hash)
        assert not verificar_senha("Senha-original-1", credencial.senha_hash)
        assert credencial.falhas_login == [] and credencial.login_bloqueado_ate is None
        abertas = sessao.scalar(
            select(func.count()).select_from(SessaoRefresh).where(
                SessaoRefresh.conta_id == conta_id, SessaoRefresh.revogado_em.is_(None)
            )
        )
        assert abertas == 0
        # O login antigo falha e o novo passa a valer.
        with pytest.raises(HTTPException):
            oauth_service._validar_credencial_para_login(sessao, email, "Senha-original-1")
        sessao.rollback()
        assert oauth_service._validar_credencial_para_login(sessao, email, "Senha-nova-2").conta_id == conta_id


def test_email_desconhecido_responde_igual_e_nao_grava(banco_migrado, cliente_e_envios):  # noqa: F811
    _, fabrica, _ = banco_migrado
    cliente, enviados = cliente_e_envios
    with fabrica() as sessao:
        antes = sessao.scalar(select(func.count()).select_from(RedefinicaoSenha))

    resposta = cliente.post("/v1/senha/esqueci", json={"email": f"{uuid4().hex}@example.com"})

    assert resposta.status_code == 202
    assert enviados == []
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(RedefinicaoSenha)) == antes


def test_link_novo_invalida_o_anterior_e_pedidos_tem_limite(banco_migrado, cliente_e_envios):  # noqa: F811
    _, fabrica, _ = banco_migrado
    cliente, enviados = cliente_e_envios
    conta_id, email = _nova_conta(fabrica)

    for _ in range(service.LIMITE_PEDIDOS + 1):
        assert cliente.post("/v1/senha/esqueci", json={"email": email}).status_code == 202

    assert len(enviados) == service.LIMITE_PEDIDOS
    primeiro, ultimo = _token(enviados[0].link), _token(enviados[-1].link)
    assert cliente.post("/v1/senha/redefinir", json={"token": primeiro, "senha": "Senha-nova-2"}).status_code == 400
    assert cliente.post("/v1/senha/redefinir", json={"token": ultimo, "senha": "Senha-nova-2"}).status_code == 204
    with fabrica() as sessao:
        total = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert total == service.LIMITE_PEDIDOS


def test_link_expirado_e_recusado(banco_migrado, cliente_e_envios):  # noqa: F811
    _, fabrica, _ = banco_migrado
    cliente, enviados = cliente_e_envios
    conta_id, email = _nova_conta(fabrica)
    cliente.post("/v1/senha/esqueci", json={"email": email})
    with fabrica.begin() as sessao:
        registro = sessao.scalar(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id))
        registro.expira_em = datetime.now(timezone.utc) - timedelta(seconds=1)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": _token(enviados[0].link), "senha": "Senha-nova-2"})

    assert resposta.status_code == 400
    with fabrica() as sessao:
        credencial = RepositorioCredenciais(sessao).buscar_por_conta_id(conta_id)
        assert verificar_senha("Senha-original-1", credencial.senha_hash)


def test_excluir_conta_apaga_os_pedidos_de_redefinicao(banco_migrado, cliente_e_envios):  # noqa: F811
    _, fabrica, _ = banco_migrado
    cliente, enviados = cliente_e_envios
    conta_id, email = _nova_conta(fabrica)
    cliente.post("/v1/senha/esqueci", json={"email": email})

    with fabrica() as sessao:
        oauth_service.remover_credencial_e_revogar_sessoes(sessao, conta_id)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": _token(enviados[0].link), "senha": "Senha-nova-2"})
    assert resposta.status_code == 400
    with fabrica() as sessao:
        restantes = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert restantes == 0
