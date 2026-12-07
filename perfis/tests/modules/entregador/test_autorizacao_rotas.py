from uuid import uuid4

import pytest

from src.core.permissoes import usuario_autenticado
from src.modules.entregador import service
from tests.modules.entregador.conftest import (
    PERMISSOES_ADMIN,
    PERMISSOES_ENTREGADOR,
    admin,
    usuario_com,
)

# (método, sufixo da URL, permissão "próprio", permissão "qualquer", corpo)
ROTAS_DO_ENTREGADOR = [
    ("get", "", "perfil:ler_proprio", "entregadores:listar", None),
    ("patch", "", "perfil:editar_proprio", "perfis:editar_qualquer", {"nome": "Nome Novo"}),
    ("patch", "/status", "entregador:operar", None, {"status_entregador": "DISPONIVEL"}),
    ("delete", "", "perfil:remover_proprio", "perfis:remover_qualquer", None),
]
IDS = ["GET", "PATCH", "PATCH status", "DELETE"]

ROTAS_DE_LISTAGEM = ["/entregadores", "/entregadores/status/DISPONIVEL"]

NOMES_SERVICE = (
    "cadastrar_entregador",
    "listar_entregadores",
    "buscar_entregador",
    "atualizar_entregador",
    "alterar_status_entregador",
    "remover_entregador",
)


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
    # As listagens respondem uma lista.
    monkeypatch.setattr(service, "listar_entregadores", lambda *_a, **_k: [])


def chamar(client, metodo, url, corpo):
    return getattr(client, metodo)(url, **({"json": corpo} if corpo is not None else {}))


def logar(app, usuario):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario


# --------------------------------------------- rotas de um entregador ({id})


@pytest.mark.parametrize("metodo, sufixo, _proprio, _qualquer, corpo", ROTAS_DO_ENTREGADOR, ids=IDS)
def test_sem_token_retorna_401(app, client, servicos_explodem, metodo, sufixo, _proprio, _qualquer, corpo):
    app.dependency_overrides.pop(usuario_autenticado)

    resposta = chamar(client, metodo, f"/entregadores/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code == 401
    assert resposta.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("metodo, sufixo, proprio, _qualquer, corpo", ROTAS_DO_ENTREGADOR, ids=IDS)
def test_dono_com_a_permissao_passa(
    app, client, servicos_inofensivos, conta_id, metodo, sufixo, proprio, _qualquer, corpo
):
    logar(app, usuario_com(proprio, conta_id=conta_id))

    resposta = chamar(client, metodo, f"/entregadores/{conta_id}{sufixo}", corpo)

    assert resposta.status_code not in (401, 403)


@pytest.mark.parametrize("metodo, sufixo, _proprio, _qualquer, corpo", ROTAS_DO_ENTREGADOR, ids=IDS)
def test_nao_acessa_recurso_de_outro_entregador(
    app, client, servicos_explodem, metodo, sufixo, _proprio, _qualquer, corpo
):
    # Entregador logado com todas as permissões do papel, mas o id é de outra conta.
    resposta = chamar(client, metodo, f"/entregadores/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code == 403
    assert resposta.json() == {"erro": True, "mensagem": "Acesso não permitido"}


@pytest.mark.parametrize("metodo, sufixo, proprio, _qualquer, corpo", ROTAS_DO_ENTREGADOR, ids=IDS)
def test_dono_sem_a_permissao_exata_retorna_403(
    app, client, servicos_explodem, conta_id, metodo, sufixo, proprio, _qualquer, corpo
):
    logar(app, usuario_com(*(PERMISSOES_ENTREGADOR - {proprio}), conta_id=conta_id))

    resposta = chamar(client, metodo, f"/entregadores/{conta_id}{sufixo}", corpo)

    assert resposta.status_code == 403


@pytest.mark.parametrize(
    "metodo, sufixo, _proprio, qualquer, corpo",
    [rota for rota in ROTAS_DO_ENTREGADOR if rota[3]],
    ids=[id_ for id_, rota in zip(IDS, ROTAS_DO_ENTREGADOR) if rota[3]],
)
def test_admin_com_permissao_qualquer_acessa_outro_entregador(
    app, client, servicos_inofensivos, metodo, sufixo, _proprio, qualquer, corpo
):
    logar(app, usuario_com(qualquer, role="ADMIN"))

    resposta = chamar(client, metodo, f"/entregadores/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code not in (401, 403)


def test_admin_nao_muda_status_operacional_do_entregador(app, client, servicos_explodem):
    # Ficar disponível/ocupado é decisão do próprio entregador: a rota não declara "qualquer".
    logar(app, admin())

    resposta = client.patch(
        f"/entregadores/{uuid4()}/status", json={"status_entregador": "DISPONIVEL"}
    )

    assert resposta.status_code == 403


def test_permissao_de_outro_papel_nao_libera(app, client, servicos_explodem, conta_id):
    # Uma LOJA tem perfil:*_proprio, mas não entregador:operar.
    logar(
        app,
        usuario_com(
            "perfil:ler_proprio", "loja:operar", conta_id=conta_id, role="LOJA"
        ),
    )

    resposta = client.patch(
        f"/entregadores/{conta_id}/status", json={"status_entregador": "DISPONIVEL"}
    )

    assert resposta.status_code == 403


# ------------------------------------------------------- rotas de listagem


@pytest.mark.parametrize("url", ROTAS_DE_LISTAGEM)
def test_listagem_sem_token_retorna_401(app, client, servicos_explodem, url):
    app.dependency_overrides.pop(usuario_autenticado)

    assert client.get(url).status_code == 401


@pytest.mark.parametrize("url", ROTAS_DE_LISTAGEM)
def test_listagem_exige_entregadores_listar(app, client, servicos_explodem, url):
    # O próprio entregador não lista os outros (CPF, CNH e telefone ficam expostos).
    resposta = client.get(url)

    assert resposta.status_code == 403


@pytest.mark.parametrize("url", ROTAS_DE_LISTAGEM)
def test_listagem_com_entregadores_listar_passa(app, client, servicos_inofensivos, url):
    logar(app, usuario_com("entregadores:listar", role="ADMIN"))

    assert client.get(url).status_code == 200


@pytest.mark.parametrize("url", ROTAS_DE_LISTAGEM)
def test_listagem_nao_aceita_outras_permissoes_de_admin(app, client, servicos_explodem, url):
    logar(app, usuario_com(*(PERMISSOES_ADMIN - {"entregadores:listar"}), role="ADMIN"))

    assert client.get(url).status_code == 403
