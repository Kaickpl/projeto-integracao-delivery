from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.database import get_db
from src.core.permissoes import UsuarioAutenticado, usuario_autenticado
from src.modules.admin import router  # ajuste para o caminho real

PERMISSOES_ADMIN = frozenset(
    {
        "perfis:listar",
        "admins:criar",
        "perfis:editar_qualquer",
        "perfis:alterar_status",
        "perfis:remover_qualquer",
    }
)


class BancoFalso:
    pass


def usuario_com(*permissoes: str, conta_id: UUID | None = None) -> UsuarioAutenticado:
    return UsuarioAutenticado(
        conta_id=conta_id or uuid4(),
        role="ADMIN",
        permissoes=frozenset(permissoes),
    )


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[get_db] = lambda: BancoFalso()
    # Por padrão o usuário tem todas as permissões; os testes de autorização
    # trocam ou removem este override.
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(*PERMISSOES_ADMIN)
    return app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)

@pytest.fixture
def perfil_payload():
    """Compatível com PerfilAdminResponse."""
    return {
        "id": str(uuid4()),
        "tipo": "ADMIN",  # ajuste ao valor real de TipoPerfil.ADMIN
        "nome": "Fulano de Tal",
        "cpf_cnpj": "52998224725",
        "email": "fulano@exemplo.com",
        "telefone": "81999999999",
        "data_nascimento": "1990-01-15",
        "idade": 36,
        "status": "ATIVO",  # ajuste ao valor real de StatusConta.ATIVO
        "criado_em": "2026-01-01T12:00:00Z",
        "atualizado_em": "2026-01-01T12:00:00Z",
    }


@pytest.fixture
def admin_payload():
    """Corpo válido para AdminCreate (52998224725 é um CPF válido de teste)."""
    return {
        "nome": "Novo Admin",
        "cpf_cnpj": "529.982.247-25",
        "email": "novo.admin@exemplo.com",
        "senha": "senha123",
        "telefone": "81999999999",
        "data_nascimento": "1990-01-15",
    }