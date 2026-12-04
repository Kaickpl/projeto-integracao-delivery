from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.modules.endereco.schemas import (
    CepResponse,
    EnderecoCreate,
    EnderecoResponse,
    EnderecoUpdate,
    _validar_cep,
    _validar_uf,
)


@pytest.fixture
def dados():
    return {
        "cep": "55290-000",
        "logradouro": "Rua das Flores",
        "numero": "100",
        "bairro": "Centro",
        "cidade": "Garanhuns",
        "uf": "pe",
    }


# ------------------------------------------------------------ EnderecoCreate


def test_create_normaliza_cep_e_uf(dados):
    endereco = EnderecoCreate(**dados)

    assert endereco.cep == "55290000"
    assert endereco.uf == "PE"
    assert endereco.complemento is None
    assert endereco.referencia is None


def test_create_uf_com_espacos_e_minuscula(dados):
    dados["uf"] = " pe "

    assert EnderecoCreate(**dados).uf == "PE"


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("cep", "123"),
        ("cep", "abcdefgh"),
        ("uf", "XX"),
        ("uf", "P"),
        ("logradouro", "A"),
        ("numero", ""),
        ("numero", "12345678901"),
        ("bairro", "A"),
        ("cidade", "A"),
        ("complemento", "x" * 101),
        ("referencia", "x" * 151),
    ],
)
def test_create_rejeita_valores_invalidos(dados, campo, valor):
    dados[campo] = valor

    with pytest.raises(ValidationError):
        EnderecoCreate(**dados)


@pytest.mark.parametrize("campo", ["cep", "logradouro", "numero", "bairro", "cidade", "uf"])
def test_create_exige_campos_obrigatorios(dados, campo):
    del dados[campo]

    with pytest.raises(ValidationError):
        EnderecoCreate(**dados)


# ------------------------------------------------------------ EnderecoUpdate


def test_update_vazio_e_valido():
    assert EnderecoUpdate().model_dump(exclude_unset=True) == {}


def test_update_so_marca_campos_enviados():
    endereco = EnderecoUpdate(numero="200")

    assert endereco.model_dump(exclude_unset=True) == {"numero": "200"}


def test_update_normaliza_cep_e_uf():
    endereco = EnderecoUpdate(cep="55.290-000", uf="sp")

    assert endereco.cep == "55290000"
    assert endereco.uf == "SP"


@pytest.mark.parametrize("campo", ["cep", "logradouro", "numero", "bairro", "cidade", "uf"])
def test_update_rejeita_null_nos_campos_obrigatorios(campo):
    with pytest.raises(ValidationError):
        EnderecoUpdate(**{campo: None})


@pytest.mark.parametrize("campo", ["complemento", "referencia"])
def test_update_aceita_null_para_apagar_complemento_e_referencia(campo):
    endereco = EnderecoUpdate(**{campo: None})

    assert endereco.model_dump(exclude_unset=True) == {campo: None}


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("cep", "123"),
        ("uf", "XX"),
        ("logradouro", "A"),
        ("numero", ""),
        ("numero", "12345678901"),
        ("bairro", "A"),
        ("cidade", "A"),
    ],
)
def test_update_rejeita_valores_invalidos(campo, valor):
    with pytest.raises(ValidationError):
        EnderecoUpdate(**{campo: valor})


# ------------------------------------------ funções auxiliares (ramo None)


def test_validar_cep_aceita_none():
    # O ramo `None` não é alcançado pelos schemas (o validador de nulo roda
    # antes), por isso é testado direto.
    assert _validar_cep(None) is None


def test_validar_uf_aceita_none():
    assert _validar_uf(None) is None


def test_validar_cep_limpa_e_valida():
    assert _validar_cep("55290-000") == "55290000"

    with pytest.raises(ValueError):
        _validar_cep("123")


def test_validar_uf_normaliza_e_valida():
    assert _validar_uf(" pe ") == "PE"

    with pytest.raises(ValueError):
        _validar_uf("XX")


# ------------------------------------------------- respostas


def test_endereco_response_le_de_atributos():
    modelo = SimpleNamespace(
        cep="55290000",
        logradouro="Rua das Flores",
        numero="100",
        complemento=None,
        bairro="Centro",
        cidade="Garanhuns",
        uf="PE",
        referencia=None,
        id="nao-deve-aparecer",
    )

    resposta = EnderecoResponse.model_validate(modelo)

    assert resposta.cep == "55290000"
    assert "id" not in resposta.model_dump()


def test_cep_response_aceita_logradouro_e_bairro_nulos():
    resposta = CepResponse(
        cep="55290000", logradouro=None, bairro=None, cidade="Garanhuns", uf="PE"
    )

    assert resposta.logradouro is None
    assert resposta.bairro is None