"""Troca de senha contra o PostgreSQL local descartável (TEST_DATABASE_URL)."""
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
def cliente():
    with TestClient(app) as cliente:
        yield cliente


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


def _pedir(cliente, email):
    return cliente.post("/v1/senha/esqueci", json={"email": email})


def test_email_e_nova_senha_trocam_a_senha_uma_vez_e_revogam_sessoes(banco_migrado, cliente):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)

    resposta = _pedir(cliente, email.upper())
    assert resposta.status_code == 200
    token = resposta.json()["token"]
    assert resposta.json()["expira_em_minutos"] == 10
    with fabrica() as sessao:
        registro = sessao.scalar(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id))
        assert registro.token_hash != token and len(registro.token_hash) == 64
        assert timedelta(minutes=9) < registro.expira_em - registro.criado_em <= timedelta(minutes=10)

    assert cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"}).status_code == 204
    reuso = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-3"})
    assert reuso.status_code == 400
    assert reuso.json() == {"detail": service.MENSAGEM_PEDIDO_INVALIDO}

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


def test_email_sem_conta_recebe_404_e_nao_grava(banco_migrado, cliente):  # noqa: F811
    _, fabrica, _ = banco_migrado
    with fabrica() as sessao:
        antes = sessao.scalar(select(func.count()).select_from(RedefinicaoSenha))

    resposta = _pedir(cliente, f"{uuid4().hex}@example.com")

    assert resposta.status_code == 404
    assert resposta.json() == {"detail": service.MENSAGEM_SEM_CONTA}
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(RedefinicaoSenha)) == antes


def test_pedido_novo_invalida_o_anterior_e_ha_limite(banco_migrado, cliente):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)

    respostas = [_pedir(cliente, email) for _ in range(service.LIMITE_PEDIDOS + 1)]

    assert [r.status_code for r in respostas] == [200] * service.LIMITE_PEDIDOS + [429]
    primeiro, ultimo = respostas[0].json()["token"], respostas[service.LIMITE_PEDIDOS - 1].json()["token"]
    assert cliente.post("/v1/senha/redefinir", json={"token": primeiro, "senha": "Senha-nova-2"}).status_code == 400
    assert cliente.post("/v1/senha/redefinir", json={"token": ultimo, "senha": "Senha-nova-2"}).status_code == 204
    with fabrica() as sessao:
        total = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert total == service.LIMITE_PEDIDOS


def test_pedido_vencido_e_recusado(banco_migrado, cliente):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    token = _pedir(cliente, email).json()["token"]
    with fabrica.begin() as sessao:
        registro = sessao.scalar(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id))
        registro.expira_em = datetime.now(timezone.utc) - timedelta(seconds=1)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"})

    assert resposta.status_code == 400
    with fabrica() as sessao:
        credencial = RepositorioCredenciais(sessao).buscar_por_conta_id(conta_id)
        assert verificar_senha("Senha-original-1", credencial.senha_hash)


def test_excluir_conta_apaga_os_pedidos_de_troca(banco_migrado, cliente):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    token = _pedir(cliente, email).json()["token"]

    with fabrica() as sessao:
        oauth_service.remover_credencial_e_revogar_sessoes(sessao, conta_id)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"})
    assert resposta.status_code == 400
    with fabrica() as sessao:
        restantes = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert restantes == 0
