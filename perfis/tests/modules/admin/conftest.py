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
    return TestClient(app)