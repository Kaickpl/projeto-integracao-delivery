import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.erros import registrar_tratamento_de_erros
from src.core.exceptions import CepNaoEncontrado, DadosInvalidos, ServicoIndisponivel
from src.modules.endereco import router, service
from tests.modules.endereco.conftest import RespostaFalsa


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router.router)
    registrar_tratamento_de_erros(app)  # handler real das exceções de negócio
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------- com o service substituído


def test_buscar_cep_retorna_200_e_repassa_o_cep(client, monkeypatch):
    recebidos = []
    retorno = {
        "cep": "55290000",
        "logradouro": "Rua das Flores",
        "bairro": "Centro",
        "cidade": "Garanhuns",
        "uf": "PE",
    }
    monkeypatch.setattr(service, "consultar_cep", lambda cep: recebidos.append(cep) or retorno)

    resposta = client.get("/enderecos/cep/55290-000")

    assert resposta.status_code == 200
    assert resposta.json() == retorno
    assert recebidos == ["55290-000"]


def test_buscar_cep_unico_aceita_logradouro_e_bairro_nulos(client, monkeypatch):
    retorno = {
        "cep": "55290000",
        "logradouro": None,
        "bairro": None,
        "cidade": "Garanhuns",
        "uf": "PE",
    }
    monkeypatch.setattr(service, "consultar_cep", lambda cep: retorno)

    resposta = client.get("/enderecos/cep/55290000")

    assert resposta.status_code == 200
    assert resposta.json()["logradouro"] is None
    assert resposta.json()["bairro"] is None


@pytest.mark.parametrize(
    "erro, status",
    [
        (CepNaoEncontrado(), 404),
        (DadosInvalidos("CEP deve ter 8 dígitos"), 422),
        (ServicoIndisponivel("fora do ar"), 503),
    ],
)
def test_erros_de_negocio_viram_o_status_e_o_corpo_certos(client, monkeypatch, erro, status):
    def explodir(_cep):
        raise erro

    monkeypatch.setattr(service, "consultar_cep", explodir)

    resposta = client.get("/enderecos/cep/55290000")

    assert resposta.status_code == status
    assert resposta.json() == {"erro": True, "mensagem": erro.mensagem}


def test_rota_nao_exige_token(client, monkeypatch):
    monkeypatch.setattr(
        service,
        "consultar_cep",
        lambda cep: {"cep": cep, "logradouro": None, "bairro": None, "cidade": "X", "uf": "PE"},
    )

    resposta = client.get("/enderecos/cep/55290000")

    assert resposta.status_code not in (401, 403)


# ------------------------------------------- com o service real + ViaCEP falso


def test_rota_e_service_juntos_devolvem_200(client, viacep, resposta_viacep):
    viacep["resposta"] = RespostaFalsa(200, resposta_viacep)

    resposta = client.get("/enderecos/cep/55290-000")

    assert resposta.status_code == 200
    assert resposta.json()["cidade"] == "Garanhuns"
    assert resposta.json()["uf"] == "PE"


def test_rota_e_service_juntos_cep_curto_retorna_422(client, viacep):
    resposta = client.get("/enderecos/cep/123")

    assert resposta.status_code == 422
    assert resposta.json() == {"erro": True, "mensagem": "CEP deve ter 8 dígitos"}
    assert viacep["urls"] == []


def test_rota_e_service_juntos_cep_inexistente_retorna_404(client, viacep):
    viacep["resposta"] = RespostaFalsa(200, {"erro": True})

    resposta = client.get("/enderecos/cep/99999999")

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "CEP não encontrado"}


def test_rota_e_service_juntos_viacep_fora_do_ar_retorna_503(client, viacep):
    viacep["resposta"] = RespostaFalsa(500)

    resposta = client.get("/enderecos/cep/55290000")

    assert resposta.status_code == 503


@pytest.mark.xfail(
    strict=True,
    reason="service devolve cidade/uf None e a rota responde 500 em vez de 503",
)
def test_rota_e_service_juntos_json_sem_cidade_ou_uf_retorna_503(client, viacep):
    viacep["resposta"] = RespostaFalsa(200, {})

    resposta = client.get("/enderecos/cep/55290000")

    assert resposta.status_code == 503