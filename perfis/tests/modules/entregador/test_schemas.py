from datetime import date

import pytest
from pydantic import ValidationError

from src.modules.entregador.schemas import (
    MENSAGEM_VEICULO_SEM_DOCUMENTOS,
    EntregadorCreate,
    EntregadorUpdate,
    faltam_documentos_do_veiculo,
)
from src.modules.perfil_usuario.entregador import TipoVeiculo
from tests.modules.entregador.conftest import CNH_VALIDA, CPF_VALIDO


@pytest.fixture
def dados():
    return {
        "nome": "João Entregador",
        "cpf_cnpj": CPF_VALIDO,
        "data_nascimento": date(1995, 8, 20),
        "email": "joao@exemplo.com",
        "senha": "senha123",
        "telefone": "81988887777",
        "tipo_veiculo": TipoVeiculo.CARRO,
        "placa": "ABC1234",
        "cnh": CNH_VALIDA,
    }


# --------------------------------------------- faltam_documentos_do_veiculo


@pytest.mark.parametrize(
    "tipo, placa, cnh, faltam",
    [
        (TipoVeiculo.BICICLETA, None, None, False),
        (TipoVeiculo.BICICLETA, "ABC1234", CNH_VALIDA, False),
        (TipoVeiculo.MOTO, "ABC1234", CNH_VALIDA, False),
        (TipoVeiculo.MOTO, None, CNH_VALIDA, True),
        (TipoVeiculo.MOTO, "ABC1234", None, True),
        (TipoVeiculo.CARRO, None, None, True),
    ],
)
def test_so_bicicleta_dispensa_placa_e_cnh(tipo, placa, cnh, faltam):
    assert faltam_documentos_do_veiculo(tipo, placa, cnh) is faltam


# ------------------------------------------------------------ EntregadorCreate


@pytest.mark.parametrize(
    "placa, esperada",
    [("ABC1234", "ABC1234"), ("abc-1234", "ABC1234"), ("abc 1d23", "ABC1D23")],
    ids=["antiga", "antiga-com-hifen", "mercosul-minuscula"],
)
def test_create_normaliza_placa_antiga_e_mercosul(dados, placa, esperada):
    assert EntregadorCreate(**{**dados, "placa": placa}).placa == esperada


def test_create_limpa_cpf_e_cnh(dados):
    entregador = EntregadorCreate(
        **{**dados, "cpf_cnpj": "529.982.247-25", "cnh": "123 456 789 00"}
    )

    assert entregador.cpf_cnpj == CPF_VALIDO
    assert entregador.cnh == CNH_VALIDA


@pytest.mark.parametrize("cnh", ["1234567890", "123456789012", "11111111111", "12345678901"])
def test_create_rejeita_cnh_invalida(dados, cnh):
    with pytest.raises(ValidationError, match="CNH inválida"):
        EntregadorCreate(**{**dados, "cnh": cnh})


@pytest.mark.parametrize("placa", ["AB1234", "ABCD123", "1BC1234", "ABC12D3"])
def test_create_rejeita_placa_invalida(dados, placa):
    with pytest.raises(ValidationError, match="Placa inválida"):
        EntregadorCreate(**{**dados, "placa": placa})


@pytest.mark.parametrize("campo", ["placa", "cnh"])
def test_create_veiculo_motorizado_exige_documentos(dados, campo):
    with pytest.raises(ValidationError, match=MENSAGEM_VEICULO_SEM_DOCUMENTOS):
        EntregadorCreate(**{**dados, campo: None})


def test_create_bicicleta_sem_documentos(dados):
    entregador = EntregadorCreate(
        **{**dados, "tipo_veiculo": TipoVeiculo.BICICLETA, "placa": None, "cnh": None}
    )

    assert entregador.placa is None
    assert entregador.cnh is None


def test_create_rejeita_data_de_nascimento_no_futuro(dados):
    with pytest.raises(ValidationError, match="futuro"):
        EntregadorCreate(**{**dados, "data_nascimento": date(2999, 1, 1)})


# ------------------------------------------------------------ EntregadorUpdate


def test_update_vazio_nao_marca_nenhum_campo():
    assert EntregadorUpdate().model_dump(exclude_unset=True) == {}


@pytest.mark.parametrize("campo", ["nome", "email", "telefone", "tipo_veiculo"])
def test_update_nao_aceita_null_nos_campos_obrigatorios(campo):
    with pytest.raises(ValidationError, match="Não pode ser nulo"):
        EntregadorUpdate(**{campo: None})


@pytest.mark.parametrize("campo", ["placa", "cnh"])
def test_update_aceita_null_em_placa_e_cnh(campo):
    assert EntregadorUpdate(**{campo: None}).model_dump(exclude_unset=True) == {campo: None}


def test_update_normaliza_placa_e_cnh():
    dados = EntregadorUpdate(placa="xyz-9a87", cnh="123.456.789-00")

    assert dados.placa == "XYZ9A87"
    assert dados.cnh == CNH_VALIDA


def test_update_valida_placa_e_cnh():
    with pytest.raises(ValidationError) as erro:
        EntregadorUpdate(placa="XYZ", cnh="123")

    campos = {item["loc"][0] for item in erro.value.errors()}
    assert campos == {"placa", "cnh"}
