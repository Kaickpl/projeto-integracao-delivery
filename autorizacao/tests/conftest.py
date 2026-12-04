import os
from types import SimpleNamespace
from uuid import uuid4

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://teste:teste@localhost:5432/nao_conectar",
)

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError

import src.main as principal
from src.core.database import get_db
from src.main import app
from src.modules.papeis import (
    AuditoriaRbac,
    PapelConta,
    PapelPermissao,
    Permissao,
    PermissaoClienteServico,
)

SEGREDO_PERFIS = "segredo-perfis"
SEGREDO_AUTH = "segredo-auth"
ISSUER = "http://auth-teste"

CATALOGO = {
    "rbac:gerenciar": "Gerir papéis e permissões",
    "perfis:listar": "Listar perfis",
    "perfil:ler_proprio": "Ler o próprio perfil",
    "loja:operar": "Abrir e fechar a loja",
}

POLITICA = {
    "ADMIN": {"rbac:gerenciar", "perfis:listar"},
    "CLIENTE": {"perfil:ler_proprio"},
    "LOJA": {"perfil:ler_proprio", "loja:operar"},
    "ENTREGADOR": {"perfil:ler_proprio"},
}

_PG = postgresql.dialect()


def _parametros(comando) -> dict:
    return comando.compile(dialect=_PG).params


class _Resultado:
    def __init__(self, itens):
        self._itens = list(itens)

    def all(self):
        return self._itens

    def first(self):
        return self._itens[0] if self._itens else None


class BancoRbac:
    """PostgreSQL em memória para as consultas que o serviço faz.

    `falhas` recebe os modelos cujas leituras/escritas devem levantar
    SQLAlchemyError, para simular o banco indisponível em um ponto específico.
    """

    def __init__(
        self,
        papeis_conta=None,
        politica=None,
        catalogo=None,
        auditoria=None,
        escopos=None,
        falhas=(),
    ):
        self.papeis_conta = dict(papeis_conta or {})
        fonte = POLITICA if politica is None else politica
        self.politica = {papel: set(perms) for papel, perms in fonte.items()}
        self.catalogo = dict(CATALOGO if catalogo is None else catalogo)
        self.auditoria = list(auditoria or [])
        self.escopos = set(escopos or ())
        self.falhas = set(falhas)
        self.pendentes = []
        self.consultas = []
        self.commits = 0
        self.rollbacks = 0

    def _talvez_falhar(self, modelo):
        if modelo in self.falhas:
            raise SQLAlchemyError("banco indisponível")

    # -- leitura ---------------------------------------------------------

    def get(self, modelo, chave):
        self._talvez_falhar(modelo)
        if modelo is PapelConta:
            role = self.papeis_conta.get(chave)
            return None if role is None else SimpleNamespace(conta_id=chave, role=role)
        if modelo is Permissao:
            descricao = self.catalogo.get(chave)
            return None if descricao is None else SimpleNamespace(codigo=chave, descricao=descricao)
        raise AssertionError(f"get inesperado em {modelo}")

    def scalars(self, consulta):
        modelo = consulta.column_descriptions[0]["entity"]
        self._talvez_falhar(modelo)
        self.consultas.append(consulta)
        params = _parametros(consulta)
        if modelo is PapelPermissao:
            return _Resultado(sorted(self.politica.get(params["role_1"], ())))
        if modelo is Permissao:
            return _Resultado(
                SimpleNamespace(codigo=codigo, descricao=descricao)
                for codigo, descricao in sorted(self.catalogo.items())
            )
        if modelo is AuditoriaRbac:
            return _Resultado(self.auditoria)
        if modelo is PermissaoClienteServico:
            return _Resultado(
                sorted(
                    escopo
                    for client_id, audiencia, escopo in self.escopos
                    if client_id == params["client_id_1"]
                    and audiencia == params["audiencia_1"]
                )
            )
        raise AssertionError(f"consulta inesperada em {modelo}")

    # -- escrita ---------------------------------------------------------

    def execute(self, comando):
        tabela = comando.table.name
        modelo = {"papeis_permissoes": PapelPermissao, "papeis_conta": PapelConta}[tabela]
        self._talvez_falhar(modelo)
        params = _parametros(comando)

        if modelo is PapelPermissao and comando.is_insert:
            atuais = self.politica.setdefault(params["role"], set())
            if params["permissao"] in atuais:
                return _Resultado([])
            atuais.add(params["permissao"])
            return _Resultado([SimpleNamespace(permissao=params["permissao"])])

        if modelo is PapelPermissao and comando.is_delete:
            atuais = self.politica.setdefault(params["role_1"], set())
            if params["permissao_1"] not in atuais:
                return _Resultado([])
            atuais.discard(params["permissao_1"])
            return _Resultado([SimpleNamespace(permissao=params["permissao_1"])])

        if modelo is PapelConta and comando.is_insert:
            conta_id, role = params["conta_id"], params["role"]
            if self.papeis_conta.get(conta_id) == role:
                return _Resultado([])
            self.papeis_conta[conta_id] = role
            return _Resultado([SimpleNamespace(conta_id=conta_id)])

        if modelo is PapelConta and comando.is_delete:
            role = self.papeis_conta.pop(params["conta_id_1"], None)
            return _Resultado([] if role is None else [SimpleNamespace(role=role)])

        raise AssertionError(f"comando inesperado em {tabela}")

    def add(self, objeto):
        self.pendentes.append(objeto)

    def commit(self):
        self.commits += 1
        self.auditoria.extend(self.pendentes)
        self.pendentes.clear()

    def rollback(self):
        self.rollbacks += 1
        self.pendentes.clear()

    def acoes_auditadas(self):
        return [
            (registro.ator, registro.acao, registro.papel, registro.permissao, registro.conta_id)
            for registro in self.auditoria
        ]


class Introspeccao:
    """Substitui o Auth: responde à introspecção conforme as sessões cadastradas."""

    def __init__(self):
        self.sessoes = {}
        self.chamadas = []

    def emitir(self, conta_id, role, token=None):
        token = token or f"token-{uuid4()}"
        self.sessoes[token] = {
            "active": True,
            "sub": str(conta_id),
            "role": role,
            "jti": str(uuid4()),
        }
        return token

    def __call__(self, url, **kwargs):
        self.chamadas.append((url, kwargs))
        corpo = self.sessoes.get(kwargs["json"]["token"], {"active": False})
        return SimpleNamespace(status_code=200, json=lambda: corpo)


@pytest.fixture
def configuracao(monkeypatch):
    valores = SimpleNamespace(
        AUTHENTICACAO_URL="http://auth-teste/",
        AUTHENTICACAO_ISSUER=ISSUER,
        AUTHENTICACAO_SERVICE_TOKEN=SecretStr(SEGREDO_AUTH),
        INTERNAL_SERVICE_TOKEN=SecretStr(SEGREDO_PERFIS),
        INTEGRATION_TIMEOUT_SECONDS=1,
    )
    monkeypatch.setattr(principal, "settings", valores)
    return valores


@pytest.fixture
def auth(monkeypatch):
    introspeccao = Introspeccao()
    monkeypatch.setattr(principal.httpx, "post", introspeccao)
    return introspeccao


@pytest.fixture
def banco():
    return BancoRbac()


@pytest.fixture
def cliente(configuracao, auth, banco):
    app.dependency_overrides[get_db] = lambda: banco
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def admin(auth, banco):
    """Conta ADMIN com papel no RBAC e sessão ativa no Auth."""
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "ADMIN"
    token = auth.emitir(conta_id, "ADMIN")
    return SimpleNamespace(
        conta_id=conta_id,
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.fixture
def loja(auth, banco):
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "LOJA"
    token = auth.emitir(conta_id, "LOJA")
    return SimpleNamespace(
        conta_id=conta_id,
        headers={"Authorization": f"Bearer {token}"},
    )
