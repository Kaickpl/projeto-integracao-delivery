from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError

from src.core import email as modulo_email
from src.core.database import get_db
from src.main import app
from src.modules.recuperacao_senha import router as rotas
from src.modules.recuperacao_senha import service

LINK = service.LinkRedefinicao(
    email="cliente@example.com",
    link="http://localhost:3000/redefinir-senha#token=token-sintetico-de-teste",
    minutos=30,
)


class BancoFalso:
    def __init__(self):
        self.rollbacks = 0

    def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def banco():
    db = BancoFalso()

    def _db():
        yield db

    app.dependency_overrides[get_db] = _db
    try:
        yield db
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def envios(monkeypatch):
    enviados = []
    monkeypatch.setattr(service, "enviar_link_por_email", enviados.append)
    return enviados


def test_pedido_responde_igual_com_e_sem_conta_e_so_envia_para_conta(monkeypatch, banco, envios):
    pedidos = {"cliente@example.com": LINK}
    monkeypatch.setattr(service, "solicitar_redefinicao", lambda _db, email: pedidos.get(email))
    cliente = TestClient(app)

    existente = cliente.post("/v1/senha/esqueci", json={"email": "cliente@example.com"})
    inexistente = cliente.post("/v1/senha/esqueci", json={"email": "ninguem@example.com"})

    assert existente.status_code == inexistente.status_code == 202
    assert existente.json() == inexistente.json() == {"mensagem": rotas.MENSAGEM_PEDIDO}
    assert envios == [LINK]
    assert "token" not in existente.text


def test_pedido_recusa_email_invalido_e_falha_fechado_sem_banco(monkeypatch, banco, envios):
    cliente = TestClient(app)
    assert cliente.post("/v1/senha/esqueci", json={"email": "sem-arroba"}).status_code == 422
    assert cliente.post("/v1/senha/esqueci", json={"email": "a" * 250 + "@example.com"}).status_code == 422

    def falhar(*_args):
        raise SQLAlchemyError("fora do ar")

    monkeypatch.setattr(service, "solicitar_redefinicao", falhar)
    resposta = cliente.post("/v1/senha/esqueci", json={"email": "cliente@example.com"})
    assert resposta.status_code == 503
    assert banco.rollbacks == 1
    assert envios == []


def test_redefinir_troca_senha_e_traduz_erros(monkeypatch, banco):
    chamadas = []
    monkeypatch.setattr(service, "redefinir_senha", lambda _db, token, senha: chamadas.append((token, senha)))
    cliente = TestClient(app)
    token = "t" * 43

    assert cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "nova-senha"}).status_code == 204
    assert chamadas == [(token, "nova-senha")]

    def link_invalido(*_args):
        raise HTTPException(400, service.MENSAGEM_LINK_INVALIDO)

    monkeypatch.setattr(service, "redefinir_senha", link_invalido)
    resposta = cliente.post("/v1/senha/redefinir", json={"token": token, "senha": "nova-senha"})
    assert resposta.status_code == 400
    assert resposta.json() == {"detail": service.MENSAGEM_LINK_INVALIDO}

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


# ---------- envio de e-mail ----------


def _config_smtp(**valores):
    base = dict(
        SMTP_HOST="smtp.example.test",
        SMTP_PORT=587,
        SMTP_SEGURANCA="starttls",
        SMTP_USUARIO="usuario",
        SMTP_SENHA=SecretStr("senha-smtp"),
        SMTP_REMETENTE="Delivery <nao-responda@example.test>",
    )
    return SimpleNamespace(**{**base, **valores})


class SmtpFalso:
    instancias = []

    def __init__(self, host, porta, timeout=None, context=None):
        self.host, self.porta, self.context = host, porta, context
        self.passos = []
        self.mensagens = []
        SmtpFalso.instancias.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def starttls(self, context=None):
        self.passos.append("starttls")

    def login(self, usuario, senha):
        self.passos.append(("login", usuario, senha))

    def send_message(self, mensagem):
        self.mensagens.append(mensagem)


@pytest.fixture
def smtp(monkeypatch):
    SmtpFalso.instancias = []
    monkeypatch.setattr(modulo_email.smtplib, "SMTP", SmtpFalso)
    monkeypatch.setattr(modulo_email.smtplib, "SMTP_SSL", SmtpFalso)
    return SmtpFalso


def test_link_por_email_usa_starttls_login_e_leva_o_link(monkeypatch, smtp):
    monkeypatch.setattr(modulo_email, "Settings", _config_smtp)

    assert service.enviar_link_por_email(LINK) is True

    conexao = smtp.instancias[0]
    assert (conexao.host, conexao.porta) == ("smtp.example.test", 587)
    assert conexao.passos == ["starttls", ("login", "usuario", "senha-smtp")]
    mensagem = conexao.mensagens[0]
    assert mensagem["To"] == LINK.email
    assert mensagem["Subject"] == "Redefinição de senha"
    texto = mensagem.get_body(preferencelist=("plain",)).get_content()
    html = mensagem.get_body(preferencelist=("html",)).get_content()
    assert LINK.link in texto and "30 minutos" in texto
    assert f'href="{LINK.link}"' in html


def test_email_sem_smtp_nao_conecta(monkeypatch, smtp, caplog):
    monkeypatch.setattr(modulo_email, "Settings", lambda: _config_smtp(SMTP_HOST=""))
    assert modulo_email.enviar_email("a@example.com", "Assunto", "texto") is False
    assert smtp.instancias == []
    assert "SMTP_HOST" in caplog.text


def test_email_ssl_sem_usuario_e_falha_sem_vazar_conteudo(monkeypatch, smtp, caplog):
    monkeypatch.setattr(
        modulo_email,
        "Settings",
        lambda: _config_smtp(SMTP_SEGURANCA="ssl", SMTP_PORT=465, SMTP_USUARIO=""),
    )
    assert modulo_email.enviar_email("a@example.com", "Assunto", "texto") is True
    assert smtp.instancias[0].context is not None
    assert smtp.instancias[0].passos == []

    def recusar(*_args, **_kwargs):
        raise ConnectionRefusedError("recusado")

    monkeypatch.setattr(modulo_email.smtplib, "SMTP_SSL", recusar)
    assert service.enviar_link_por_email(LINK) is False
    assert "ConnectionRefusedError" in caplog.text
    assert LINK.link not in caplog.text
    assert LINK.email not in caplog.text


# ---------- serviço com sessão falsa (a versão com banco real está no teste de Postgres) ----------
from datetime import datetime, timedelta, timezone  # noqa: E402
from uuid import uuid4  # noqa: E402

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
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(SENHA_RECUPERACAO_MINUTOS=30, SENHA_RECUPERACAO_URL="http://front.test/redefinir-senha"),
    )
    monkeypatch.setattr(service, "gerar_hash_senha", lambda senha: f"hash:{senha}")
    return contas


def _conta(contas):
    credencial = SimpleNamespace(
        conta_id=uuid4(), email="cliente@example.com", senha_hash="hash:antiga",
        falhas_login=[AGORA], login_bloqueado_ate=AGORA + timedelta(minutes=5),
    )
    contas[credencial.conta_id] = credencial
    return credencial


def test_solicitar_sem_conta_ou_no_limite_nao_cria_link(credenciais):
    db = SessaoRoteirizada()
    assert service.solicitar_redefinicao(db, "ninguem@example.com") is None
    assert (db.rollbacks, db.adicionados) == (1, [])

    _conta(credenciais)
    db = SessaoRoteirizada(AGORA, service.LIMITE_PEDIDOS)
    assert service.solicitar_redefinicao(db, "cliente@example.com") is None
    assert (db.rollbacks, db.commits, db.adicionados) == (1, 0, [])


def test_solicitar_cria_link_com_hash_e_validade(credenciais):
    credencial = _conta(credenciais)
    db = SessaoRoteirizada(AGORA, 0)

    pedido = service.solicitar_redefinicao(db, "CLIENTE@example.com")

    token = pedido.link.split("#token=", 1)[1]
    assert pedido.link.startswith("http://front.test/redefinir-senha#token=")
    assert (pedido.email, pedido.minutos) == (credencial.email, 30)
    registro = db.adicionados[0]
    assert registro.conta_id == credencial.conta_id
    assert registro.token_hash == service._resumo(token) != token
    assert registro.expira_em == AGORA + timedelta(minutes=30)
    assert (db.commits, len(db.execucoes)) == (1, 1)


def test_redefinir_recusa_link_desconhecido_usado_ou_vencido(credenciais):
    credencial = _conta(credenciais)
    with pytest.raises(HTTPException) as erro:
        service.redefinir_senha(SessaoRoteirizada(None), "token", "nova-senha")
    assert erro.value.status_code == 400

    for usado_em, expira_em in [(AGORA, AGORA + timedelta(minutes=5)), (None, AGORA)]:
        registro = SimpleNamespace(id=uuid4(), usado_em=usado_em, expira_em=expira_em)
        db = SessaoRoteirizada(credencial.conta_id, registro, AGORA)
        with pytest.raises(HTTPException):
            service.redefinir_senha(db, "token", "nova-senha")
        assert (db.rollbacks, db.commits) == (1, 0)
    assert credencial.senha_hash == "hash:antiga"


def test_redefinir_troca_senha_limpa_bloqueio_e_revoga(credenciais):
    credencial = _conta(credenciais)
    registro = SimpleNamespace(id=uuid4(), usado_em=None, expira_em=AGORA + timedelta(minutes=5))
    db = SessaoRoteirizada(credencial.conta_id, registro, AGORA)

    service.redefinir_senha(db, "token", "nova-senha")

    assert credencial.senha_hash == "hash:nova-senha"
    assert (credencial.falhas_login, credencial.login_bloqueado_ate) == ([], None)
    assert registro.usado_em == AGORA
    # Outros links, sessões de refresh e códigos de autorização da conta.
    assert (db.commits, len(db.execucoes)) == (1, 3)
