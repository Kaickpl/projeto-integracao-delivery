from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.database import get_db
from src.core.erros import registrar_tratamento_de_erros
from src.core.permissoes import UsuarioAutenticado, usuario_autenticado
from src.modules.entregador import router, service

PERMISSOES_ENTREGADOR = frozenset(
    {
        "perfil:ler_proprio",
        "perfil:editar_proprio",
        "perfil:remover_proprio",
        "entregador:operar",
    }
)
PERMISSOES_ADMIN = frozenset(
    {
        "perfis:listar",
        "perfis:editar_qualquer",
        "perfis:alterar_status",
        "perfis:remover_qualquer",
        "admins:criar",
        "entregadores:listar",
    }
)

CPF_VALIDO = "52998224725"
CNH_VALIDA = "12345678900"


class BancoFalso:
    pass


def usuario_com(
    *permissoes: str, conta_id: UUID | None = None, role: str = "ENTREGADOR"
) -> UsuarioAutenticado:
    return UsuarioAutenticado(
        conta_id=conta_id or uuid4(),
        role=role,
        permissoes=frozenset(permissoes),
    )


def admin() -> UsuarioAutenticado:
    return usuario_com(*PERMISSOES_ADMIN, role="ADMIN")


class ServicoFalso:
    """Substitui uma função do service e guarda como ela foi chamada."""

    def __init__(self, retorno=None, erro=None):
        self.retorno = retorno
        self.erro = erro
        self.chamadas = []

    def __call__(self, *args, **kwargs):
        self.chamadas.append((args, kwargs))
        if self.erro:
            raise self.erro
        return self.retorno


@pytest.fixture
def instalar(monkeypatch):
    def _instalar(nome, retorno=None, erro=None):
        falso = ServicoFalso(retorno, erro)
        monkeypatch.setattr(service, nome, falso)
        return falso

    return _instalar


@pytest.fixture
def conta_id():
    """Conta do entregador logado nos testes de rota."""
    return uuid4()


@pytest.fixture
def app(conta_id):
    app = FastAPI()
    app.include_router(router.router)
    # Mesmo formato de erro do main.py: {"erro": true, "mensagem": "..."}.
    registrar_tratamento_de_erros(app)
    app.dependency_overrides[get_db] = lambda: BancoFalso()
    # Usuário logado: dono de `conta_id`, com as permissões do papel ENTREGADOR.
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        *PERMISSOES_ENTREGADOR, conta_id=conta_id
    )
    return app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def entregador_payload(conta_id):
    """Compatível com EntregadorResponse."""
    return {
        "id": str(conta_id),
        "nome": "João Entregador",
        "cpf_cnpj": CPF_VALIDO,
        "email": "joao@exemplo.com",
        "telefone": "81988887777",
        "status": "ATIVO",
        "tipo_veiculo": "MOTO",
        "placa": "ABC1D23",
        "cnh": CNH_VALIDA,
        "status_entregador": "INATIVO",
        "criado_em": "2026-01-01T12:00:00Z",
        "atualizado_em": "2026-01-01T12:00:00Z",
    }


@pytest.fixture
def entregador_create_payload():
    """Corpo válido para EntregadorCreate (documentos com pontuação de propósito)."""
    return {
        "nome": "João Entregador",
        "cpf_cnpj": "529.982.247-25",
        "data_nascimento": "1995-08-20",
        "email": "joao@exemplo.com",
        "senha": "senha123",
        "telefone": "81988887777",
        "tipo_veiculo": "MOTO",
        "placa": "abc-1d23",
        "cnh": "123.456.789-00",
    }
