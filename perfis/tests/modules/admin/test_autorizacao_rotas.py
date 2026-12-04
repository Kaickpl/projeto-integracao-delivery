from uuid import uuid4

import pytest

from src.core.permissoes import usuario_autenticado
from src.modules.admin import service
from tests.modules.admin.conftest import PERMISSOES_ADMIN, usuario_com  # ajuste o import ao seu layout

ID = uuid4()

ROTAS = [
    ("get", "/admin/perfis", "perfis:listar"),
    ("get", f"/admin/perfis/{ID}", "perfis:listar"),
    ("post", "/admin/admins", "admins:criar"),
    ("patch", f"/admin/perfis/{ID}", "perfis:editar_qualquer"),
    ("patch", f"/admin/perfis/{ID}/status", "perfis:alterar_status"),
    ("delete", f"/admin/perfis/{ID}", "perfis:remover_qualquer"),
]
IDS = [f"{m.upper()} {u.replace(str(ID), '{id}')}" for m, u, _ in ROTAS]


@pytest.fixture
def servicos_explodem(monkeypatch):
    """Garante que nenhuma regra de negócio roda quando a autorização falha."""

    def explodir(*_a, **_k):
        raise AssertionError("service não deveria ser chamado")

    for nome in (
        "listar_perfis", "buscar_perfil", "criar_admin",
        "atualizar_perfil", "alterar_status", "remover_perfil",
    ):
        monkeypatch.setattr(service, nome, explodir)


@pytest.mark.parametrize("metodo, url, _permissao", ROTAS, ids=IDS)
def test_sem_token_retorna_401(app, client, servicos_explodem, metodo, url, _permissao):
    app.dependency_overrides.pop(usuario_autenticado)  # usa a autenticação real

    resposta = getattr(client, metodo)(url)

    assert resposta.status_code == 401
    assert resposta.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("metodo, url, permissao", ROTAS, ids=IDS)
def test_sem_a_permissao_exata_retorna_403(
    app, client, servicos_explodem, metodo, url, permissao
):
    outras = PERMISSOES_ADMIN - {permissao}
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(*outras)

    resposta = getattr(client, metodo)(url)

    assert resposta.status_code == 403
    assert resposta.json()["detail"] == "Acesso não permitido"


@pytest.mark.parametrize("metodo, url, _permissao", ROTAS, ids=IDS)
def test_sem_nenhuma_permissao_retorna_403(
    app, client, servicos_explodem, metodo, url, _permissao
):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com()

    resposta = getattr(client, metodo)(url)

    assert resposta.status_code == 403

@pytest.fixture
def servicos_inofensivos(monkeypatch):
    """Service falso que não faz nada: só interessa saber se a autorização passou."""
    for nome in (
        "listar_perfis", "buscar_perfil", "criar_admin",
        "atualizar_perfil", "alterar_status", "remover_perfil",
    ):
        monkeypatch.setattr(service, nome, lambda *_a, **_k: None)


@pytest.mark.parametrize("metodo, url, permissao", ROTAS, ids=IDS)
def test_com_a_permissao_a_autorizacao_passa(
    app, client, servicos_inofensivos, metodo, url, permissao
):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(permissao)

    resposta = getattr(client, metodo)(url)

    assert resposta.status_code not in (401, 403)