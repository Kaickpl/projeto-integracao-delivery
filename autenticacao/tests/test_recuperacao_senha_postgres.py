"""Troca de senha contra o PostgreSQL local descartável (TEST_DATABASE_URL)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from src.core.security import verificar_senha
from src.main import app
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.oauth import service as oauth_service
from src.modules.recuperacao_senha import service
from src.modules.recuperacao_senha.models import RedefinicaoSenha
from src.modules.sessoes.models import SessaoRefresh, SessaoSSO
from tests.test_credenciais_postgres import banco_migrado  # noqa: F401  (fixture do banco)


@pytest.fixture(autouse=True)
def caixa(banco_migrado, monkeypatch):
    mensagens = []

    def enviar(destino, _assunto, texto):
        mensagens.append((destino, texto.split("#token=")[1].split()[0]))
        return True

    monkeypatch.setattr(service, "enviar_email", enviar)
    return mensagens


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
        sessao.add(SessaoSSO(
            id=uuid4(),
            conta_id=conta_id,
            token_hash=uuid4().hex * 2,
            expira_em=datetime.now(timezone.utc) + timedelta(days=7),
        ))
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


def test_link_do_email_troca_a_senha_uma_vez_e_revoga_sessoes(banco_migrado, cliente, caixa):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)

    resposta = _pedir(cliente, email.upper())
    assert resposta.status_code == 202
    destino, token = caixa[0]
    assert destino == email
    assert token not in resposta.text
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
        sso = sessao.scalar(select(SessaoSSO).where(SessaoSSO.conta_id == conta_id))
        assert sso.revogado_em is not None
        # O login antigo falha e o novo passa a valer.
        with pytest.raises(HTTPException):
            oauth_service._validar_credencial_para_login(sessao, email, "Senha-original-1")
        sessao.rollback()
        assert oauth_service._validar_credencial_para_login(sessao, email, "Senha-nova-2").conta_id == conta_id


def test_email_sem_conta_recebe_202_sem_envio(banco_migrado, cliente, caixa):  # noqa: F811
    _, fabrica, _ = banco_migrado
    with fabrica() as sessao:
        antes = sessao.scalar(select(func.count()).select_from(RedefinicaoSenha))

    resposta = _pedir(cliente, f"{uuid4().hex}@example.com")

    assert resposta.status_code == 202
    assert not caixa
    with fabrica() as sessao:
        assert sessao.scalar(select(func.count()).select_from(RedefinicaoSenha)) == antes


def test_novo_envio_invalida_o_anterior_e_ha_limite(banco_migrado, cliente, caixa):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)

    respostas = [_pedir(cliente, email) for _ in range(service.LIMITE_PEDIDOS + 1)]

    desconhecido = _pedir(cliente, f"{uuid4().hex}@example.com")
    assert len(caixa) == service.LIMITE_PEDIDOS
    for resposta in respostas:
        assert (resposta.status_code, resposta.content, resposta.headers) == (
            202, desconhecido.content, desconhecido.headers,
        )
    primeiro, ultimo = caixa[0][1], caixa[-1][1]
    assert cliente.post("/v1/senha/redefinir", json={"token": primeiro, "senha": "Senha-nova-2"}).status_code == 400
    assert cliente.post("/v1/senha/redefinir", json={"token": ultimo, "senha": "Senha-nova-2"}).status_code == 204
    with fabrica() as sessao:
        total = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert total == service.LIMITE_PEDIDOS
    with fabrica.begin() as sessao:
        for pedido in sessao.scalars(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)):
            pedido.criado_em -= service.JANELA_PEDIDOS
    assert _pedir(cliente, email).status_code == 202
    assert len(caixa) == service.LIMITE_PEDIDOS + 1


def test_pedido_vencido_e_recusado(banco_migrado, cliente, caixa):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    assert _pedir(cliente, email).status_code == 202
    _, token = caixa[0]
    with fabrica.begin() as sessao:
        registro = sessao.scalar(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id))
        registro.expira_em = datetime.now(timezone.utc) - timedelta(seconds=1)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"})

    assert resposta.status_code == 400
    with fabrica() as sessao:
        credencial = RepositorioCredenciais(sessao).buscar_por_conta_id(conta_id)
        assert verificar_senha("Senha-original-1", credencial.senha_hash)


def test_excluir_conta_apaga_os_pedidos_de_troca(banco_migrado, cliente, caixa):  # noqa: F811
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    assert _pedir(cliente, email).status_code == 202
    _, token = caixa[0]

    with fabrica() as sessao:
        oauth_service.remover_credencial_e_revogar_sessoes(sessao, conta_id)

    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"})
    assert resposta.status_code == 400
    with fabrica() as sessao:
        restantes = sessao.scalar(
            select(func.count()).select_from(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)
        )
        assert restantes == 0


def test_falha_no_envio_libera_vaga_e_preserva_senha_e_link(banco_migrado, cliente, caixa, monkeypatch):
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    for _ in range(service.LIMITE_PEDIDOS - 1):
        assert _pedir(cliente, email).status_code == 202
    ultimo_link = caixa[-1][1]
    enviar = service.enviar_email

    with monkeypatch.context() as m:
        m.setattr(service, "enviar_email", lambda *_: False)
        assert _pedir(cliente, email).status_code == 202

    with fabrica() as db:
        credencial = RepositorioCredenciais(db).buscar_por_conta_id(conta_id)
        assert verificar_senha("Senha-original-1", credencial.senha_hash)
        ultimo = db.scalar(select(RedefinicaoSenha).where(
            RedefinicaoSenha.token_hash == service._resumo(ultimo_link),
        ))
        assert ultimo.expira_em > datetime.now(timezone.utc)
        assert len(caixa) == service.LIMITE_PEDIDOS - 1

    def observar_antes_do_aceite(*args):
        with fabrica() as db:
            ultimo = db.scalar(select(RedefinicaoSenha).where(
                RedefinicaoSenha.token_hash == service._resumo(ultimo_link),
            ))
            assert ultimo.expira_em > datetime.now(timezone.utc)
        return enviar(*args)

    monkeypatch.setattr(service, "enviar_email", observar_antes_do_aceite)
    assert _pedir(cliente, email).status_code == 202
    assert len(caixa) == service.LIMITE_PEDIDOS
    assert cliente.post(
        "/v1/senha/redefinir", json={"token": ultimo_link, "senha": "Senha-nova-2"},
    ).status_code == 400


def test_uso_unico_e_envio_pendente_invalidado(banco_migrado, cliente, caixa):
    _, fabrica, _ = banco_migrado
    _, email = _nova_conta(fabrica)
    assert _pedir(cliente, email).status_code == 202
    _, token = caixa[0]
    with fabrica() as db:
        pendente = service.solicitar_redefinicao(db, email)

    token_pendente = pendente.url.split("#token=")[1]
    assert cliente.post(
        "/v1/senha/redefinir", json={"token": token_pendente, "senha": "Senha-nova-2"},
    ).status_code == 400

    barreira = Barrier(2)

    def redefinir(_):
        barreira.wait(timeout=10)
        with TestClient(app) as app_cliente:
            return app_cliente.post(
                "/v1/senha/redefinir", json={"token": token, "senha": "Senha-nova-2"},
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(redefinir, range(2))) == [204, 400]
    with fabrica() as db:
        service._registrar_envio(db, pendente, True)
        reserva = db.get(RedefinicaoSenha, pendente.id)
        assert reserva.enviado_em is not None
        assert reserva.expira_em <= reserva.enviado_em
    assert cliente.post(
        "/v1/senha/redefinir", json={"token": token_pendente, "senha": "Outra-senha"},
    ).status_code == 400


def test_reservas_concorrentes_respeitam_limite_e_expiram(banco_migrado):
    _, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    barreira = Barrier(service.LIMITE_PEDIDOS + 1)

    def reservar(_):
        with fabrica() as db:
            barreira.wait(timeout=10)
            return service.solicitar_redefinicao(db, email)

    with ThreadPoolExecutor(service.LIMITE_PEDIDOS + 1) as pool:
        reservas = [reserva for reserva in pool.map(reservar, range(service.LIMITE_PEDIDOS + 1)) if reserva]
    assert len(reservas) == service.LIMITE_PEDIDOS
    with fabrica.begin() as db:
        for pedido in db.scalars(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)):
            pedido.criado_em -= service.PRAZO_ENVIO
    with fabrica() as db:
        assert service.solicitar_redefinicao(db, email) is not None


def test_migracao_expira_token_legado_e_preserva_cota(banco_migrado):
    config, fabrica, _ = banco_migrado
    conta_id, email = _nova_conta(fabrica)
    tokens = [uuid4().hex for _ in range(service.LIMITE_PEDIDOS)]
    command.downgrade(config, "e8f4a2b6c910")
    try:
        with fabrica.begin() as db:
            for token in tokens:
                db.execute(text("""
                    INSERT INTO autenticacao.redefinicoes_senha
                        (id, conta_id, token_hash, expira_em)
                    VALUES (:id, :conta_id, :hash, now() + interval '10 minutes')
                """), {
                    "id": uuid4(), "conta_id": conta_id, "hash": service._resumo(token),
                })
    finally:
        command.upgrade(config, "head")
    with fabrica() as db:
        assert service.solicitar_redefinicao(db, email) is None
        registros = db.scalars(select(RedefinicaoSenha).where(RedefinicaoSenha.conta_id == conta_id)).all()
        assert len(registros) == service.LIMITE_PEDIDOS
        assert all(r.expira_em <= datetime.now(timezone.utc) and r.enviado_em for r in registros)
        with pytest.raises(HTTPException) as erro:
            service.redefinir_senha(db, tokens[0], "Senha-nova-2")
        assert erro.value.status_code == 400
