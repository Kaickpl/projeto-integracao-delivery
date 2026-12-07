from uuid import uuid4

import pytest

from src.core.permissoes import usuario_autenticado
from src.modules.cliente import service
from tests.modules.cliente.conftest import PERMISSOES_CLIENTE, usuario_com

# (método, permissão "próprio" exigida, corpo)
ROTAS_PROPRIAS = [
    ("get", "perfil:ler_proprio", None),
    ("patch", "perfil:editar_proprio", {"nome": "Nome Novo"}),
    ("delete", "perfil:remover_proprio", None),
]
IDS = ["GET", "PATCH", "DELETE"]

NOMES_SERVICE = ("cadastrar_cliente", "buscar_cliente", "atualizar_cliente", "remover_cliente")


@pytest.fixture
def servicos_explodem(monkeypatch):
    def explodir(*_a, **_k):
        raise AssertionError("service não deveria ser chamado")

    for nome in NOMES_SERVICE:
        monkeypatch.setattr(service, nome, explodir)


@pytest.fixture
def servicos_inofensivos(monkeypatch):
    for nome in NOMES_SERVICE:
        monkeypatch.setattr(service, nome, lambda *_a, **_k: None)


def chamar(client, metodo, url, corpo):
    return getattr(client, metodo)(url, **({"json": corpo} if corpo is not None else {}))


@pytest.mark.parametrize("metodo, _perm, corpo", ROTAS_PROPRIAS, ids=IDS)
def test_sem_token_retorna_401(app, client, servicos_explodem, metodo, _perm, corpo):
    app.dependency_overrides.pop(usuario_autenticado)

    resposta = chamar(client, metodo, f"/clientes/{uuid4()}", corpo)

    assert resposta.status_code == 401


@pytest.mark.parametrize("metodo, permissao, corpo", ROTAS_PROPRIAS, ids=IDS)
def test_dono_com_a_permissao_passa(
    app, client, servicos_inofensivos, conta_id, metodo, permissao, corpo
):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        permissao, conta_id=conta_id
    )

    resposta = chamar(client, metodo, f"/clientes/{conta_id}", corpo)

    assert resposta.status_code not in (401, 403)


@pytest.mark.parametrize("metodo, permissao, corpo", ROTAS_PROPRIAS, ids=IDS)
def test_nao_acessa_recurso_de_outro_cliente(
    app, client, servicos_explodem, conta_id, metodo, permissao, corpo
):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        *PERMISSOES_CLIENTE, conta_id=conta_id
    )

    resposta = chamar(client, metodo, f"/clientes/{uuid4()}", corpo)

    assert resposta.status_code == 403


@pytest.mark.parametrize("metodo, permissao, corpo", ROTAS_PROPRIAS, ids=IDS)
def test_dono_sem_a_permissao_exata_retorna_403(
    app, client, servicos_explodem, conta_id, metodo, permissao, corpo
):
    outras = PERMISSOES_CLIENTE - {permissao}
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        *outras, conta_id=conta_id
    )

    resposta = chamar(client, metodo, f"/clientes/{conta_id}", corpo)

    assert resposta.status_code == 403


@pytest.mark.parametrize("metodo, permissao, corpo", ROTAS_PROPRIAS, ids=IDS)
def test_permissao_de_admin_nao_libera_estas_rotas(
    app, client, servicos_explodem, metodo, permissao, corpo
):
    # As rotas de cliente só aceitam "proprio"; "qualquer" não está declarado.
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        "perfis:listar", "perfis:editar_qualquer", "perfis:remover_qualquer"
    )

    resposta = chamar(client, metodo, f"/clientes/{uuid4()}", corpo)

    assert resposta.status_code == 403