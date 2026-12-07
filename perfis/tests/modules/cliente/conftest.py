from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.database import get_db
from src.core.permissoes import UsuarioAutenticado, usuario_autenticado
from src.modules.cliente import router

PERMISSOES_CLIENTE = frozenset(
    {"perfil:ler_proprio", "perfil:editar_proprio", "perfil:remover_proprio"}
)


class BancoFalso:
    pass


def usuario_com(*permissoes: str, conta_id: UUID | None = None) -> UsuarioAutenticado:
    return UsuarioAutenticado(
        conta_id=conta_id or uuid4(),
        role="CLIENTE",
        permissoes=frozenset(permissoes),
    )


@pytest.fixture
def conta_id():
    """Conta do usuário logado nos testes de rota."""
    return uuid4()


@pytest.fixture
def app(conta_id):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[get_db] = lambda: BancoFalso()
    # Usuário logado: dono de `conta_id`, com as 3 permissões "próprio".
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        *PERMISSOES_CLIENTE, conta_id=conta_id
    )
    return app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def endereco_payload():
    """Compatível com EnderecoCreate (CEP com hífen e UF minúscula de propósito)."""
    return {
        "cep": "55290-000",
        "logradouro": "Rua das Flores",
        "numero": "100",
        "complemento": None,
        "bairro": "Centro",
        "cidade": "Garanhuns",
        "uf": "pe",
        "referencia": None,
    }


@pytest.fixture
def cliente_payload(conta_id):
    """Compatível com ClienteResponse."""
    return {
        "id": str(conta_id),
        "nome": "Maria Cliente",
        "cpf_cnpj": "52998224725",
        "email": "maria@exemplo.com",
        "telefone": "81999999999",
        "endereco": None,
        "status": "ATIVO",
        "criado_em": "2026-01-01T12:00:00Z",
        "atualizado_em": "2026-01-01T12:00:00Z",
    }


@pytest.fixture
def cliente_create_payload():
    """Corpo válido para ClienteCreate (sem endereço, que é opcional)."""
    return {
        "nome": "Maria Cliente",
        "cpf": "529.982.247-25",
        "data_nascimento": "1990-01-15",
        "email": "maria@exemplo.com",
        "senha": "senha123",
        "telefone": "81999999999",
    }