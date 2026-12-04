"""Casos de borda da introspecção no Auth: todos falham fechado."""
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

import src.main as principal

TOKEN_INVALIDO = {"erro": True, "mensagem": "Token inválido, expirado ou revogado"}
IDENTIDADE_INDISPONIVEL = {"erro": True, "mensagem": "Serviço de Identidade indisponível"}


def _responder(monkeypatch, status_code=200, corpo=None, erro_json=None):
    chamadas = []

    def json():
        if erro_json:
            raise erro_json
        return corpo

    def post(url, **kwargs):
        chamadas.append((url, kwargs))
        return SimpleNamespace(status_code=status_code, json=json)

    monkeypatch.setattr(principal.httpx, "post", post)
    return chamadas


def _sessao(conta_id, **extra):
    return {"active": True, "sub": str(conta_id), "role": "LOJA", "jti": "jti-1", **extra}


def test_introspeccao_usa_url_sem_barra_final_e_timeout(cliente, loja, auth, configuracao):
    resposta = cliente.post("/v1/tokens/validar", headers=loja.headers)

    assert resposta.status_code == 200
    url, kwargs = auth.chamadas[0]
    assert url == "http://auth-teste/v1/oauth/introspeccao"
    assert kwargs["timeout"] == configuracao.INTEGRATION_TIMEOUT_SECONDS
    assert kwargs["headers"] == {"Authorization": "Bearer segredo-auth"}


@pytest.mark.parametrize(
    "authorization",
    ["Bearer", "Bearer    ", "Basic abc", "token-sem-esquema", "Bearer " + "a" * 8193],
)
def test_cabecalho_malformado_nao_consulta_o_auth(cliente, auth, authorization):
    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": authorization})

    assert resposta.status_code == 401
    assert resposta.json() == TOKEN_INVALIDO
    assert auth.chamadas == []


def test_esquema_bearer_aceita_minusculas(cliente, loja):
    token = loja.headers["Authorization"].removeprefix("Bearer ")

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": f"bearer {token}"})

    assert resposta.status_code == 200


@pytest.mark.parametrize(
    ("status_code", "erro_json"),
    [(500, None), (401, None), (200, ValueError("corpo não é JSON"))],
)
def test_resposta_inesperada_do_auth_retorna_503(cliente, monkeypatch, status_code, erro_json):
    _responder(monkeypatch, status_code=status_code, corpo={}, erro_json=erro_json)

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": "Bearer t"})

    assert resposta.status_code == 503
    assert resposta.json() == IDENTIDADE_INDISPONIVEL


def test_timeout_do_auth_retorna_503(cliente, monkeypatch):
    def post(*_args, **_kwargs):
        raise httpx.ReadTimeout("lento")

    monkeypatch.setattr(principal.httpx, "post", post)

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": "Bearer t"})

    assert resposta.status_code == 503


@pytest.mark.parametrize(
    "corpo",
    [
        ["active", True],
        {"active": "true"},
        {"active": True, "role": "LOJA", "jti": "x"},
        {"active": True, "sub": "nao-e-uuid", "role": "LOJA", "jti": "x"},
        {"active": True, "sub": None, "role": "LOJA", "jti": "x"},
    ],
    ids=["nao-e-objeto", "active-texto", "sem-sub", "sub-invalido", "sub-nulo"],
)
def test_introspeccao_incompleta_retorna_401(cliente, monkeypatch, corpo):
    _responder(monkeypatch, corpo=corpo)

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": "Bearer t"})

    assert resposta.status_code == 401
    assert resposta.json() == TOKEN_INVALIDO


@pytest.mark.parametrize(
    "extra",
    [{"jti": None}, {"jti": 123}, {"role": "GERENTE"}, {"role": None}],
)
def test_claims_invalidas_retornam_401(cliente, banco, monkeypatch, extra):
    conta_id = uuid4()
    banco.papeis_conta[conta_id] = "LOJA"
    _responder(monkeypatch, corpo=_sessao(conta_id, **extra))

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": "Bearer t"})

    assert resposta.status_code == 401


def test_conta_sem_papel_no_rbac_retorna_401(cliente, monkeypatch):
    _responder(monkeypatch, corpo=_sessao(uuid4()))

    resposta = cliente.post("/v1/tokens/validar", headers={"Authorization": "Bearer t"})

    assert resposta.status_code == 401


def test_validar_token_com_politica_indisponivel_retorna_503(cliente, banco, loja):
    banco.falhas.add(principal.PapelPermissao)

    resposta = cliente.post("/v1/tokens/validar", headers=loja.headers)

    assert resposta.status_code == 503
    assert resposta.json() == {"erro": True, "mensagem": "Serviço de Autorização indisponível"}
