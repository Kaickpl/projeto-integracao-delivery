from uuid import uuid4

import pytest

from src.core.permissoes import usuario_autenticado
from src.modules.loja import service
from tests.modules.loja.conftest import PERMISSOES_LOJA, admin, usuario_com

# (método, sufixo da URL, permissão "próprio", permissão "qualquer", corpo)
ROTAS_PROTEGIDAS = [
    ("get", "/perfil", "perfil:ler_proprio", "perfis:listar", None),
    ("patch", "", "perfil:editar_proprio", "perfis:editar_qualquer", {"nome": "Nome Novo"}),
    ("patch", "/informacoes", "perfil:editar_proprio", "perfis:editar_qualquer", {"descricao": "Nova"}),
    ("put", "/horarios", "perfil:editar_proprio", "perfis:editar_qualquer", {"horarios": []}),
    ("patch", "/status", "loja:operar", None, {"status_funcionamento": "ABERTO"}),
    ("delete", "", "perfil:remover_proprio", "perfis:remover_qualquer", None),
]
IDS = ["GET perfil", "PATCH", "PATCH informacoes", "PUT horarios", "PATCH status", "DELETE"]

# Vitrine: qualquer pessoa vê, sem token.
ROTAS_PUBLICAS = ["", "/{id}", "/{id}/horarios"]

NOMES_SERVICE = (
    "cadastrar_loja",
    "buscar_lojas",
    "buscar_loja",
    "atualizar_perfil",
    "atualizar_informacoes",
    "listar_horarios",
    "definir_horarios",
    "alterar_status_funcionamento",
    "remover_loja",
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


def chamar(client, metodo, url, corpo):
    return getattr(client, metodo)(url, **({"json": corpo} if corpo is not None else {}))


def logar(app, usuario):
    app.dependency_overrides[usuario_autenticado] = lambda: usuario


@pytest.mark.parametrize("metodo, sufixo, _proprio, _qualquer, corpo", ROTAS_PROTEGIDAS, ids=IDS)
def test_sem_token_retorna_401(app, client, servicos_explodem, metodo, sufixo, _proprio, _qualquer, corpo):
    app.dependency_overrides.pop(usuario_autenticado)

    resposta = chamar(client, metodo, f"/lojas/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code == 401
    assert resposta.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("metodo, sufixo, proprio, _qualquer, corpo", ROTAS_PROTEGIDAS, ids=IDS)
def test_dona_com_a_permissao_passa(
    app, client, servicos_inofensivos, conta_id, metodo, sufixo, proprio, _qualquer, corpo
):
    logar(app, usuario_com(proprio, conta_id=conta_id))

    resposta = chamar(client, metodo, f"/lojas/{conta_id}{sufixo}", corpo)

    assert resposta.status_code not in (401, 403)


@pytest.mark.parametrize("metodo, sufixo, _proprio, _qualquer, corpo", ROTAS_PROTEGIDAS, ids=IDS)
def test_nao_acessa_outra_loja(app, client, servicos_explodem, metodo, sufixo, _proprio, _qualquer, corpo):
    # Loja logada com todas as permissões do papel, mas o id é de outra loja.
    resposta = chamar(client, metodo, f"/lojas/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code == 403
    assert resposta.json() == {"erro": True, "mensagem": "Acesso não permitido"}


@pytest.mark.parametrize("metodo, sufixo, proprio, _qualquer, corpo", ROTAS_PROTEGIDAS, ids=IDS)
def test_dona_sem_a_permissao_exata_retorna_403(
    app, client, servicos_explodem, conta_id, metodo, sufixo, proprio, _qualquer, corpo
):
    logar(app, usuario_com(*(PERMISSOES_LOJA - {proprio}), conta_id=conta_id))

    resposta = chamar(client, metodo, f"/lojas/{conta_id}{sufixo}", corpo)

    assert resposta.status_code == 403


@pytest.mark.parametrize(
    "metodo, sufixo, _proprio, qualquer, corpo",
    [rota for rota in ROTAS_PROTEGIDAS if rota[3]],
    ids=[id_ for id_, rota in zip(IDS, ROTAS_PROTEGIDAS) if rota[3]],
)
def test_admin_com_permissao_qualquer_acessa_outra_loja(
    app, client, servicos_inofensivos, metodo, sufixo, _proprio, qualquer, corpo
):
    logar(app, usuario_com(qualquer, role="ADMIN"))

    resposta = chamar(client, metodo, f"/lojas/{uuid4()}{sufixo}", corpo)

    assert resposta.status_code not in (401, 403)


def test_admin_nao_abre_nem_fecha_a_loja(app, client, servicos_explodem):
    # Abrir/fechar é decisão da própria loja: a rota não declara "qualquer".
    logar(app, admin())

    resposta = client.patch(f"/lojas/{uuid4()}/status", json={"status_funcionamento": "ABERTO"})

    assert resposta.status_code == 403


def test_entregador_nao_opera_loja_com_o_proprio_id(app, client, servicos_explodem, conta_id):
    # Entregador tem perfil:*_proprio, mas não loja:operar.
    logar(
        app,
        usuario_com(
            "perfil:editar_proprio", "entregador:operar", conta_id=conta_id, role="ENTREGADOR"
        ),
    )

    resposta = client.patch(f"/lojas/{conta_id}/status", json={"status_funcionamento": "ABERTO"})

    assert resposta.status_code == 403


def test_admin_sem_editar_qualquer_nao_edita(app, client, servicos_explodem):
    logar(app, usuario_com("perfis:listar", "perfis:remover_qualquer", role="ADMIN"))

    resposta = client.patch(f"/lojas/{uuid4()}", json={"nome": "Nome Novo"})

    assert resposta.status_code == 403


@pytest.mark.parametrize("sufixo", ROTAS_PUBLICAS, ids=["GET lojas", "GET loja", "GET horarios"])
def test_rotas_publicas_nao_exigem_token(app, client, monkeypatch, loja_payload, sufixo):
    app.dependency_overrides.pop(usuario_autenticado)
    monkeypatch.setattr(service, "buscar_lojas", lambda *_a, **_k: [])
    monkeypatch.setattr(service, "buscar_loja", lambda *_a, **_k: loja_payload)
    monkeypatch.setattr(service, "listar_horarios", lambda *_a, **_k: [])

    resposta = client.get("/lojas" + sufixo.replace("{id}", str(uuid4())))

    assert resposta.status_code == 200
