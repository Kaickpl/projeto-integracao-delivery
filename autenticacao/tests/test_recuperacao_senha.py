from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from src.core.database import get_db
from src.main import app
from src.modules.recuperacao_senha import router as rotas
from src.modules.recuperacao_senha import service


class BancoFalso:
    def __init__(self):
        self.rollbacks = 0

    def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def banco(monkeypatch):
    db = BancoFalso()

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    try:
        yield db
    finally:
        app.dependency_overrides.clear()


# ---------- rotas ----------


def test_pedido_responde_igual_e_envia_so_para_conta(monkeypatch, banco):
    pedido = service.LinkRedefinicao(
        uuid4(), uuid4(), "cliente@example.com",
        "http://localhost:3000/redefinir-senha#token=segredo-do-teste", 10,
    )
    enviados = []
    monkeypatch.setattr(
        service, "solicitar_redefinicao",
        lambda db, email: pedido if email == pedido.email else None,
    )
    monkeypatch.setattr(service, "enviar_link_por_email", enviados.append)
    cliente = TestClient(app)
    existente = cliente.post("/v1/senha/esqueci", json={"email": pedido.email})
    inexistente = cliente.post("/v1/senha/esqueci", json={"email": "ninguem@example.com"})

    assert existente.status_code == inexistente.status_code == 202
    assert existente.json() == inexistente.json() == {"mensagem": rotas.MENSAGEM_PEDIDO}
    assert existente.headers == inexistente.headers
    assert existente.headers["Cache-Control"] == "no-store"
    assert enviados == [pedido]
    assert "segredo-do-teste" not in repr(pedido)


def test_openapi_publica_o_contrato_de_recuperacao():
    schema = TestClient(app).get("/openapi.json").json()
    pedido = schema["paths"]["/v1/senha/esqueci"]["post"]["responses"]
    assert set(pedido) == {"202", "422", "503"}
    assert set(schema["components"]["schemas"]["PedidoAceito"]["properties"]) == {"mensagem"}
    redefinicao = schema["paths"]["/v1/senha/redefinir"]["post"]["responses"]
    assert set(redefinicao) == {"204", "400", "422", "503"}


def test_pedido_recusa_email_invalido_e_falha_fechado_sem_banco(monkeypatch, banco):
    cliente = TestClient(app)
    assert cliente.post("/v1/senha/esqueci", json={"email": "sem-arroba"}).status_code == 422
    assert cliente.post("/v1/senha/esqueci", json={"email": "a" * 250 + "@example.com"}).status_code == 422

    def falhar(*_args):
        raise SQLAlchemyError("fora do ar")

    monkeypatch.setattr(service, "solicitar_redefinicao", falhar)
    resposta = cliente.post("/v1/senha/esqueci", json={"email": "cliente@example.com"})
    assert resposta.status_code == 503
    assert banco.rollbacks == 1


def test_redefinir_troca_senha_e_traduz_erros(monkeypatch, banco):
    chamadas = []
    monkeypatch.setattr(service, "redefinir_senha", lambda _db, token, senha: chamadas.append((token, senha)))
    cliente = TestClient(app)
    token = "t" * 43

    assert cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "nova-senha"}).status_code == 204
    assert chamadas == [(token, "nova-senha")]

    def pedido_invalido(*_args):
        raise HTTPException(400, service.MENSAGEM_PEDIDO_INVALIDO)

    monkeypatch.setattr(service, "redefinir_senha", pedido_invalido)
    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "nova-senha"})
    assert resposta.status_code == 400
    assert resposta.json() == {"detail": service.MENSAGEM_PEDIDO_INVALIDO}

    def sem_banco(*_args):
        raise SQLAlchemyError("fora do ar")

    monkeypatch.setattr(service, "redefinir_senha", sem_banco)
    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "nova-senha"})
    assert resposta.status_code == 503
    assert banco.rollbacks == 1


@pytest.mark.parametrize(
    ("corpo", "campo"),
    [
        ({"token": "t" * 43, "senha": "curta"}, "senha"),
        ({"token": "t" * 43, "senha": "s" * 31}, "senha"),
        ({"token": "curto", "senha": "senha-secreta-de-teste"}, "token"),
    ],
)
def test_redefinir_valida_campos_sem_ecoar_valores(banco, caplog, corpo, campo):
    resposta = TestClient(app).post("/v1/senha/redefinir", json=corpo)
    assert resposta.status_code == 422
    assert resposta.json()["detail"][0]["loc"] == ["body", campo]
    assert corpo["senha"] not in resposta.text
    assert corpo["token"] not in resposta.text
    assert corpo["senha"] not in caplog.text
    assert corpo["token"] not in caplog.text


# ---------- serviço com sessão falsa (a versão com banco real está no teste de Postgres) ----------

AGORA = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


class SessaoRoteirizada:
    """Devolve, em ordem, os valores das consultas `scalar` e registra as escritas."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.adicionados, self.execucoes = [], []
        self.commits = self.rollbacks = 0

    def scalar(self, _consulta):
        return self.respostas.pop(0)

    def scalars(self, _consulta):
        return SimpleNamespace(all=lambda: [])

    def execute(self, consulta):
        self.execucoes.append(consulta)

    def add(self, valor):
        self.adicionados.append(valor)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def credenciais(monkeypatch):
    contas = {}

    class Repositorio:
        def __init__(self, _db):
            pass

        def buscar_por_email(self, email, bloquear=False):
            return next((c for c in contas.values() if c.email.lower() == email.lower()), None)

        def buscar_por_conta_id(self, conta_id, bloquear=False):
            return contas.get(conta_id)

    monkeypatch.setattr(service, "RepositorioCredenciais", Repositorio)
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        SENHA_RECUPERACAO_MINUTOS=10,
        SENHA_RECUPERACAO_URL="http://localhost:3000/redefinir-senha",
    ))
    monkeypatch.setattr(service, "gerar_hash_senha", lambda senha: f"hash:{senha}")
    return contas


def _conta(contas):
    credencial = SimpleNamespace(
        conta_id=uuid4(), email="cliente@example.com", senha_hash="hash:antiga",
        falhas_login=[AGORA], login_bloqueado_ate=AGORA + timedelta(minutes=5),
    )
    contas[credencial.conta_id] = credencial
    return credencial


def test_solicitar_sem_conta_e_no_limite_nao_reserva_vaga(credenciais):
    db = SessaoRoteirizada()
    assert service.solicitar_redefinicao(db, "ninguem@example.com") is None
    assert (db.rollbacks, db.adicionados) == (1, [])

    _conta(credenciais)
    db = SessaoRoteirizada(AGORA, service.LIMITE_PEDIDOS)
    assert service.solicitar_redefinicao(db, "cliente@example.com") is None
    assert (db.rollbacks, db.commits, db.adicionados) == (1, 0, [])


def test_solicitar_prepara_link_para_o_email_cadastrado_e_guarda_so_o_hash(credenciais):
    credencial = _conta(credenciais)
    db = SessaoRoteirizada(AGORA, 0)

    pedido = service.solicitar_redefinicao(db, "CLIENTE@example.com")
    token = pedido.url.split("#token=")[1]

    registro = db.adicionados[0]
    assert pedido.email == credencial.email
    assert registro.id == pedido.id
    assert registro.conta_id == credencial.conta_id
    assert registro.token_hash == service._resumo(token) != token
    assert registro.expira_em == AGORA + timedelta(minutes=10)
    assert registro.enviado_em is None
    assert (db.commits, db.execucoes) == (1, [])


def test_redefinir_recusa_pedido_desconhecido_usado_ou_vencido(credenciais):
    credencial = _conta(credenciais)
    with pytest.raises(HTTPException) as erro:
        service.redefinir_senha(SessaoRoteirizada(None), "token", "nova-senha")
    assert erro.value.status_code == 400

    for usado_em, expira_em in [(AGORA, AGORA + timedelta(minutes=5)), (None, AGORA)]:
        registro = SimpleNamespace(id=uuid4(), enviado_em=AGORA, usado_em=usado_em, expira_em=expira_em)
        db = SessaoRoteirizada(credencial.conta_id, registro, AGORA)
        with pytest.raises(HTTPException):
            service.redefinir_senha(db, "token", "nova-senha")
        assert (db.rollbacks, db.commits) == (1, 0)
    assert credencial.senha_hash == "hash:antiga"


def test_redefinir_troca_senha_limpa_bloqueio_e_revoga(credenciais):
    credencial = _conta(credenciais)
    registro = SimpleNamespace(id=uuid4(), enviado_em=AGORA, usado_em=None, expira_em=AGORA + timedelta(minutes=5))
    db = SessaoRoteirizada(credencial.conta_id, registro, AGORA)

    service.redefinir_senha(db, "token", "nova-senha")

    assert credencial.senha_hash == "hash:nova-senha"
    assert (credencial.falhas_login, credencial.login_bloqueado_ate) == ([], None)
    assert registro.usado_em == AGORA
    # Outros pedidos, sessões SSO/refresh e códigos de autorização da conta.
    assert (db.commits, len(db.execucoes)) == (1, 4)
