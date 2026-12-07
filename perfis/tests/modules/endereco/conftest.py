from types import SimpleNamespace

import httpx
import pytest

from src.modules.endereco import service


class RespostaFalsa:
    def __init__(self, status_code=200, corpo=None, json_invalido=False):
        self.status_code = status_code
        self._corpo = corpo
        self._json_invalido = json_invalido

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPError(f"status {self.status_code}")

    def json(self):
        if self._json_invalido:
            raise ValueError("json inválido")
        return self._corpo


class ClienteViaCepFalso:
    def __init__(self, estado, **kwargs):
        self.estado = estado
        estado["kwargs_client"] = kwargs

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, url):
        self.estado["urls"].append(url)
        if self.estado["erro"]:
            raise self.estado["erro"]
        return self.estado["resposta"]


@pytest.fixture
def viacep(monkeypatch):
    """Substitui o httpx e o settings usados pelo service. Nenhuma rede é acessada.

    O `httpx` é trocado só dentro do módulo do service (e não globalmente),
    para não quebrar o TestClient, que também usa httpx.
    """
    estado = {
        "resposta": RespostaFalsa(200, {}),
        "erro": None,
        "urls": [],
        "kwargs_client": None,
    }
    httpx_falso = SimpleNamespace(
        Client=lambda **kwargs: ClienteViaCepFalso(estado, **kwargs),
        HTTPError=httpx.HTTPError,
    )
    monkeypatch.setattr(service, "httpx", httpx_falso)
    monkeypatch.setattr(
        service,
        "settings",
        SimpleNamespace(VIACEP_URL="https://viacep.teste", VIACEP_TIMEOUT=3),
    )
    return estado


@pytest.fixture
def resposta_viacep():
    """Resposta típica do ViaCEP para um CEP existente."""
    return {
        "cep": "55290-000",
        "logradouro": "Rua das Flores",
        "bairro": "Centro",
        "localidade": "Garanhuns",
        "uf": "PE",
    }