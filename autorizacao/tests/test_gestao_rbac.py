from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

import src.main as principal
from src.main import app
from src.modules.papeis import AuditoriaRbac, PapelConta, PapelPermissao, Permissao

ERRO_403 = {"erro": True, "mensagem": "Permissão negada"}
ERRO_503 = {"erro": True, "mensagem": "Serviço de Autorização indisponível"}


@pytest.fixture
def admin_sem_auth(cliente):
    """ADMIN já identificado, para simular falhas do banco só na rota."""
    identidade = principal.Identidade(conta_id=uuid4(), role="ADMIN", jti="jti")
    app.dependency_overrides[principal.usuario_autenticado] = lambda: identidade
    return identidade


# ---------------------------------------------------------------------------
# Decisão de autorização
# ---------------------------------------------------------------------------


def test_verificar_permissao_concedida_ao_papel(cliente, loja):
    resposta = cliente.post(
        "/v1/autorizacao/verificar",
        headers=loja.headers,
        json={"permissao": "loja:operar"},
    )

    assert resposta.status_code == 200
    assert resposta.json() == {
        "permitido": True,
        "conta_id": str(loja.conta_id),
        "role": "LOJA",
        "permissao": "loja:operar",
    }


def test_verificar_permissao_ausente_retorna_403(cliente, loja):
    resposta = cliente.post(
        "/v1/autorizacao/verificar",
        headers=loja.headers,
        json={"permissao": "perfis:listar"},
    )

    assert resposta.status_code == 403
    assert resposta.json() == ERRO_403


def test_verificar_sem_token_retorna_401_com_www_authenticate(cliente):
    resposta = cliente.post("/v1/autorizacao/verificar", json={"permissao": "loja:operar"})

    assert resposta.status_code == 401
    assert resposta.headers["www-authenticate"] == "Bearer"
    assert resposta.json() == {"erro": True, "mensagem": "Token inválido, expirado ou revogado"}


def test_permissao_removida_vale_na_requisicao_seguinte(cliente, admin, loja):
    pedido = {"permissao": "loja:operar"}
    assert cliente.post("/v1/autorizacao/verificar", headers=loja.headers, json=pedido).status_code == 200

    remocao = cliente.delete("/v1/papeis/LOJA/permissoes/loja:operar", headers=admin.headers)
    assert remocao.status_code == 200

    depois = cliente.post("/v1/autorizacao/verificar", headers=loja.headers, json=pedido)
    assert depois.status_code == 403


def test_permissao_em_formato_invalido_retorna_422_no_formato_da_turma(cliente, loja):
    resposta = cliente.post(
        "/v1/autorizacao/verificar",
        headers=loja.headers,
        json={"permissao": "Loja Operar"},
    )

    assert resposta.status_code == 422
    corpo = resposta.json()
    assert corpo["erro"] is True
    assert corpo["mensagem"].startswith("permissao: ")


def test_corpo_ausente_retorna_422_sem_campo(cliente, loja):
    resposta = cliente.post("/v1/autorizacao/verificar", headers=loja.headers)

    assert resposta.status_code == 422
    assert resposta.json() == {"erro": True, "mensagem": "Field required"}


def test_rota_inexistente_usa_formato_de_erro_da_turma(cliente):
    resposta = cliente.get("/v1/nao-existe")

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Not Found"}


def test_health(cliente):
    assert cliente.get("/health").json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# Acesso às rotas de gestão
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metodo", "rota"),
    [
        ("get", "/v1/permissoes"),
        ("get", "/v1/papeis"),
        ("get", "/v1/papeis/LOJA/permissoes"),
        ("put", "/v1/papeis/LOJA/permissoes/perfis:listar"),
        ("delete", "/v1/papeis/LOJA/permissoes/loja:operar"),
        ("get", f"/v1/contas/{uuid4()}/papel"),
        ("get", "/v1/auditoria"),
    ],
)
def test_rotas_de_gestao_exigem_rbac_gerenciar(cliente, banco, loja, metodo, rota):
    politica_antes = {papel: set(perms) for papel, perms in banco.politica.items()}

    sem_token = getattr(cliente, metodo)(rota)
    sem_permissao = getattr(cliente, metodo)(rota, headers=loja.headers)

    assert sem_token.status_code == 401
    assert sem_permissao.status_code == 403
    assert sem_permissao.json() == ERRO_403
    assert banco.politica == politica_antes
    assert banco.auditoria == []


def test_gestao_falha_fechado_quando_politica_indisponivel(cliente, banco, admin):
    banco.falhas.add(PapelPermissao)

    resposta = cliente.get("/v1/permissoes", headers=admin.headers)

    assert resposta.status_code == 503
    assert resposta.json() == ERRO_503


# ---------------------------------------------------------------------------
# Consultas de gestão
# ---------------------------------------------------------------------------


def test_listar_catalogo_de_permissoes(cliente, admin):
    resposta = cliente.get("/v1/permissoes", headers=admin.headers)

    assert resposta.status_code == 200
    codigos = [item["codigo"] for item in resposta.json()]
    assert codigos == sorted(codigos)
    assert {"codigo": "loja:operar", "descricao": "Abrir e fechar a loja"} in resposta.json()


def test_listar_catalogo_com_banco_indisponivel(cliente, banco, admin_sem_auth):
    banco.falhas.add(Permissao)

    resposta = cliente.get("/v1/permissoes")

    assert resposta.status_code == 503
    assert resposta.json() == ERRO_503


def test_listar_papeis_traz_os_quatro_papeis(cliente, admin):
    resposta = cliente.get("/v1/papeis", headers=admin.headers)

    assert resposta.status_code == 200
    assert resposta.json() == [
        {"papel": "CLIENTE", "permissoes": ["perfil:ler_proprio"]},
        {"papel": "LOJA", "permissoes": ["loja:operar", "perfil:ler_proprio"]},
        {"papel": "ENTREGADOR", "permissoes": ["perfil:ler_proprio"]},
        {"papel": "ADMIN", "permissoes": ["perfis:listar", "rbac:gerenciar"]},
    ]


def test_listar_permissoes_de_um_papel(cliente, admin):
    resposta = cliente.get("/v1/papeis/LOJA/permissoes", headers=admin.headers)

    assert resposta.status_code == 200
    assert resposta.json() == {"papel": "LOJA", "permissoes": ["loja:operar", "perfil:ler_proprio"]}


def test_papel_fora_da_lista_retorna_422(cliente, admin):
    resposta = cliente.get("/v1/papeis/GERENTE/permissoes", headers=admin.headers)

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith("papel: ")


def test_consultar_papel_de_conta(cliente, admin, loja):
    resposta = cliente.get(f"/v1/contas/{loja.conta_id}/papel", headers=admin.headers)

    assert resposta.status_code == 200
    assert resposta.json() == {"conta_id": str(loja.conta_id), "role": "LOJA"}


def test_consultar_papel_de_conta_sem_papel_retorna_404(cliente, admin):
    resposta = cliente.get(f"/v1/contas/{uuid4()}/papel", headers=admin.headers)

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Papel não associado"}


def test_consultar_papel_de_conta_com_banco_indisponivel(cliente, banco, admin_sem_auth):
    banco.falhas.add(PapelConta)

    resposta = cliente.get(f"/v1/contas/{uuid4()}/papel")

    assert resposta.status_code == 503
    assert resposta.json() == ERRO_503


# ---------------------------------------------------------------------------
# Concessão e remoção de permissões
# ---------------------------------------------------------------------------


def test_conceder_permissao_e_idempotente_e_audita_uma_vez(cliente, banco, admin):
    rota = "/v1/papeis/LOJA/permissoes/perfis:listar"

    primeira = cliente.put(rota, headers=admin.headers)
    repetida = cliente.put(rota, headers=admin.headers)

    assert primeira.status_code == repetida.status_code == 200
    assert repetida.json() == {
        "papel": "LOJA",
        "permissoes": ["loja:operar", "perfil:ler_proprio", "perfis:listar"],
    }
    assert banco.acoes_auditadas() == [
        (str(admin.conta_id), "PERMISSAO_CONCEDIDA", "LOJA", "perfis:listar", None)
    ]
    assert banco.commits == 2


def test_conceder_permissao_fora_do_catalogo_retorna_404(cliente, banco, admin):
    resposta = cliente.put("/v1/papeis/LOJA/permissoes/pedidos:cancelar", headers=admin.headers)

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Permissão não encontrada"}
    assert "pedidos:cancelar" not in banco.politica["LOJA"]
    assert banco.auditoria == []


def test_conceder_permissao_com_formato_invalido_retorna_422(cliente, admin):
    resposta = cliente.put("/v1/papeis/LOJA/permissoes/LOJA-OPERAR", headers=admin.headers)

    assert resposta.status_code == 422


def test_conceder_permissao_com_banco_indisponivel_desfaz(cliente, banco, admin_sem_auth):
    banco.falhas.add(Permissao)

    resposta = cliente.put("/v1/papeis/LOJA/permissoes/perfis:listar")

    assert resposta.status_code == 503
    assert resposta.json() == ERRO_503
    assert banco.rollbacks == 1
    assert banco.commits == 0


def test_remover_permissao_e_idempotente_e_audita_uma_vez(cliente, banco, admin):
    rota = "/v1/papeis/LOJA/permissoes/loja:operar"

    primeira = cliente.delete(rota, headers=admin.headers)
    repetida = cliente.delete(rota, headers=admin.headers)

    assert primeira.status_code == repetida.status_code == 200
    assert repetida.json() == {"papel": "LOJA", "permissoes": ["perfil:ler_proprio"]}
    assert banco.acoes_auditadas() == [
        (str(admin.conta_id), "PERMISSAO_REMOVIDA", "LOJA", "loja:operar", None)
    ]


def test_nao_remove_rbac_gerenciar_do_admin(cliente, banco, admin):
    resposta = cliente.delete("/v1/papeis/ADMIN/permissoes/rbac:gerenciar", headers=admin.headers)

    assert resposta.status_code == 409
    assert resposta.json() == {
        "erro": True,
        "mensagem": "A permissão rbac:gerenciar não pode ser removida do papel ADMIN",
    }
    assert "rbac:gerenciar" in banco.politica["ADMIN"]
    assert banco.auditoria == []


def test_remover_permissao_fora_do_catalogo_retorna_404(cliente, admin):
    resposta = cliente.delete("/v1/papeis/LOJA/permissoes/pedidos:cancelar", headers=admin.headers)

    assert resposta.status_code == 404


def test_remover_permissao_com_banco_indisponivel_desfaz(cliente, banco, admin_sem_auth):
    banco.falhas.add(PapelPermissao)
    app.dependency_overrides[principal.exigir_gestor] = lambda: admin_sem_auth

    resposta = cliente.delete("/v1/papeis/LOJA/permissoes/loja:operar")

    assert resposta.status_code == 503
    assert banco.rollbacks == 1
    assert banco.auditoria == []


# ---------------------------------------------------------------------------
# Auditoria
# ---------------------------------------------------------------------------


def _registro(id_, acao, **campos):
    return SimpleNamespace(
        id=id_,
        ocorrido_em=datetime(2026, 11, 30, 12, id_, tzinfo=timezone.utc),
        ator="servico:perfis",
        acao=acao,
        papel=campos.get("papel"),
        permissao=campos.get("permissao"),
        conta_id=campos.get("conta_id"),
    )


def test_listar_auditoria_sem_filtros_usa_paginacao_padrao(cliente, banco, admin):
    conta_id = uuid4()
    banco.auditoria = [_registro(2, "PAPEL_ASSOCIADO", papel="LOJA", conta_id=conta_id)]

    resposta = cliente.get("/v1/auditoria", headers=admin.headers)

    assert resposta.status_code == 200
    assert resposta.json() == [
        {
            "id": 2,
            "ocorrido_em": "2026-11-30T12:02:00Z",
            "ator": "servico:perfis",
            "acao": "PAPEL_ASSOCIADO",
            "papel": "LOJA",
            "permissao": None,
            "conta_id": str(conta_id),
        }
    ]
    consulta = banco.consultas[-1]
    assert consulta.column_descriptions[0]["entity"] is AuditoriaRbac
    assert consulta.compile().params == {"param_1": 50, "param_2": 0}


def test_listar_auditoria_aplica_filtros_e_paginacao(cliente, banco, admin):
    conta_id = uuid4()

    resposta = cliente.get(
        "/v1/auditoria",
        headers=admin.headers,
        params={
            "papel": "LOJA",
            "permissao": "loja:operar",
            "conta_id": str(conta_id),
            "skip": 10,
            "limit": 5,
        },
    )

    assert resposta.status_code == 200
    assert banco.consultas[-1].compile().params == {
        "papel_1": "LOJA",
        "permissao_1": "loja:operar",
        "conta_id_1": conta_id,
        "param_1": 5,
        "param_2": 10,
    }


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"skip": -1}, {"permissao": "INVALIDA"}, {"papel": "GERENTE"}],
)
def test_listar_auditoria_valida_parametros(cliente, admin, params):
    resposta = cliente.get("/v1/auditoria", headers=admin.headers, params=params)

    assert resposta.status_code == 422
    assert resposta.json()["erro"] is True


def test_listar_auditoria_com_banco_indisponivel(cliente, banco, admin_sem_auth):
    banco.falhas.add(AuditoriaRbac)

    resposta = cliente.get("/v1/auditoria")

    assert resposta.status_code == 503
    assert resposta.json() == ERRO_503
