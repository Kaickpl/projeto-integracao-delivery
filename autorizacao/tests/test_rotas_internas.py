from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

import src.main as principal
from tests.conftest import SEGREDO_AUTH, SEGREDO_PERFIS

PERFIS = {"Authorization": f"Bearer {SEGREDO_PERFIS}"}
AUTH = {"Authorization": f"Bearer {SEGREDO_AUTH}"}
ERRO_CREDENCIAL = {"erro": True, "mensagem": "Credencial de serviço inválida"}


# ---------------------------------------------------------------------------
# Autenticação entre serviços
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Bearer ", "Bearer errado", SEGREDO_PERFIS + "x", f"Basic {SEGREDO_PERFIS}"],
)
def test_autenticar_rejeita_credencial_diferente(authorization):
    with pytest.raises(HTTPException) as erro:
        principal.autenticar(authorization, SEGREDO_PERFIS)

    assert erro.value.status_code == 401


def test_autenticar_aceita_com_ou_sem_prefixo_bearer():
    principal.autenticar(f"Bearer {SEGREDO_PERFIS}", SEGREDO_PERFIS)
    principal.autenticar(SEGREDO_PERFIS, SEGREDO_PERFIS)


def test_autenticar_recusa_tudo_quando_segredo_nao_configurado():
    with pytest.raises(HTTPException):
        principal.autenticar("Bearer ", "")
    with pytest.raises(HTTPException):
        principal.autenticar(None, "")


def test_segredo_vazio_no_ambiente_bloqueia_rotas_internas(cliente, configuracao):
    configuracao.INTERNAL_SERVICE_TOKEN = SecretStr("")

    resposta = cliente.put(
        f"/v1/interno/contas/{uuid4()}/papel",
        headers={"Authorization": "Bearer "},
        json={"role": "CLIENTE"},
    )

    assert resposta.status_code == 401


def test_token_de_perfis_nao_abre_rotas_do_auth_e_vice_versa(cliente):
    conta_id = uuid4()

    consulta = cliente.get(f"/v1/interno/contas/{conta_id}/papel", headers=PERFIS)
    associacao = cliente.put(
        f"/v1/interno/contas/{conta_id}/papel", headers=AUTH, json={"role": "CLIENTE"}
    )
    remocao = cliente.delete(f"/v1/interno/contas/{conta_id}/papel", headers=AUTH)

    assert consulta.status_code == associacao.status_code == remocao.status_code == 401
    assert consulta.json() == ERRO_CREDENCIAL


# ---------------------------------------------------------------------------
# Consultas usadas pelo Auth
# ---------------------------------------------------------------------------


def test_auth_consulta_papel_da_conta(cliente, banco):
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "ENTREGADOR"

    resposta = cliente.get(f"/v1/interno/contas/{conta_id}/papel", headers=AUTH)

    assert resposta.status_code == 200
    assert resposta.json() == {"conta_id": str(conta_id), "role": "ENTREGADOR"}


def test_auth_consulta_conta_sem_papel_retorna_404(cliente):
    resposta = cliente.get(f"/v1/interno/contas/{uuid4()}/papel", headers=AUTH)

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Papel não associado"}


def test_auth_consulta_escopos_do_cliente_por_audiencia(cliente, banco):
    banco.escopos = {
        ("financeiro-worker", "https://perfis.test", "perfis:ler"),
        ("financeiro-worker", "https://perfis.test", "contas:ler"),
        ("financeiro-worker", "https://outro.test", "pagamentos:ler"),
        ("catalogo-worker", "https://perfis.test", "perfis:ler"),
    }

    resposta = cliente.get(
        "/v1/interno/clientes/financeiro-worker/permissoes",
        headers=AUTH,
        params={"audiencia": "https://perfis.test"},
    )

    assert resposta.status_code == 200
    assert resposta.json() == {
        "client_id": "financeiro-worker",
        "audiencia": "https://perfis.test",
        "escopos": ["contas:ler", "perfis:ler"],
    }


def test_auth_consulta_escopos_exige_audiencia(cliente):
    resposta = cliente.get("/v1/interno/clientes/worker/permissoes", headers=AUTH)

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith("audiencia: ")


# ---------------------------------------------------------------------------
# Associação e remoção de papel feitas por Perfis
# ---------------------------------------------------------------------------


def test_perfis_associa_papel_e_audita(cliente, banco):
    conta_id = uuid4()

    resposta = cliente.put(
        f"/v1/interno/contas/{conta_id}/papel", headers=PERFIS, json={"role": "CLIENTE"}
    )

    assert resposta.status_code == 200
    assert resposta.json() == {"conta_id": str(conta_id), "role": "CLIENTE"}
    assert banco.papeis_conta[conta_id] == "CLIENTE"
    assert banco.acoes_auditadas() == [
        ("servico:perfis", "PAPEL_ASSOCIADO", "CLIENTE", None, conta_id)
    ]


def test_repetir_associacao_nao_duplica_auditoria(cliente, banco):
    conta_id = uuid4()
    rota = f"/v1/interno/contas/{conta_id}/papel"

    cliente.put(rota, headers=PERFIS, json={"role": "LOJA"})
    repetida = cliente.put(rota, headers=PERFIS, json={"role": "LOJA"})

    assert repetida.status_code == 200
    assert len(banco.auditoria) == 1


def test_mudanca_de_papel_e_auditada(cliente, banco):
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "CLIENTE"

    resposta = cliente.put(
        f"/v1/interno/contas/{conta_id}/papel", headers=PERFIS, json={"role": "ENTREGADOR"}
    )

    assert resposta.status_code == 200
    assert banco.papeis_conta[conta_id] == "ENTREGADOR"
    assert banco.acoes_auditadas() == [
        ("servico:perfis", "PAPEL_ASSOCIADO", "ENTREGADOR", None, conta_id)
    ]


def test_papel_desconhecido_retorna_400(cliente, banco):
    conta_id = uuid4()

    resposta = cliente.put(
        f"/v1/interno/contas/{conta_id}/papel", headers=PERFIS, json={"role": "GERENTE"}
    )

    assert resposta.status_code == 400
    assert resposta.json() == {"erro": True, "mensagem": "Papel inválido"}
    assert conta_id not in banco.papeis_conta
    assert banco.auditoria == []


def test_conta_id_invalido_retorna_422(cliente):
    resposta = cliente.put(
        "/v1/interno/contas/nao-e-uuid/papel", headers=PERFIS, json={"role": "CLIENTE"}
    )

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith("conta_id: ")


def test_perfis_remove_papel_e_audita(cliente, banco):
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "LOJA"

    resposta = cliente.delete(f"/v1/interno/contas/{conta_id}/papel", headers=PERFIS)

    assert resposta.status_code == 204
    assert resposta.content == b""
    assert conta_id not in banco.papeis_conta
    assert banco.acoes_auditadas() == [
        ("servico:perfis", "PAPEL_REMOVIDO", "LOJA", None, conta_id)
    ]


def test_remover_papel_inexistente_e_idempotente(cliente, banco):
    resposta = cliente.delete(f"/v1/interno/contas/{uuid4()}/papel", headers=PERFIS)

    assert resposta.status_code == 204
    assert banco.auditoria == []
    assert banco.commits == 1


def test_token_da_conta_removida_deixa_de_valer(cliente, banco, loja):
    antes = cliente.post("/v1/tokens/validar", headers=loja.headers)
    cliente.delete(f"/v1/interno/contas/{loja.conta_id}/papel", headers=PERFIS)
    depois = cliente.post("/v1/tokens/validar", headers=loja.headers)

    assert antes.status_code == 200
    assert depois.status_code == 401
