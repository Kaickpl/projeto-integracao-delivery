from datetime import time

import pytest
from pydantic import ValidationError

from src.modules.loja.schemas import (
    MENSAGEM_TEMPO_ESTIMADO,
    Horario,
    HorariosUpdate,
    LojaCreate,
    LojaInformacoesUpdate,
    LojaPerfilUpdate,
    tempo_estimado_invalido,
)
from src.modules.perfil_usuario.horario_funcionamento import DiaSemana
from tests.modules.loja.conftest import CNPJ_VALIDO


@pytest.fixture
def dados(loja_create_payload):
    return loja_create_payload


def horario(dia, abre, fecha):
    return {"dia_semana": dia, "abre": abre, "fecha": fecha}


# ------------------------------------------------------ tempo_estimado_invalido


@pytest.mark.parametrize(
    "minimo, maximo, invalido",
    [
        (None, None, False),
        (30, None, False),
        (None, 30, False),
        (30, 30, False),
        (30, 50, False),
        (50, 30, True),
    ],
)
def test_tempo_estimado_so_falha_com_maximo_menor(minimo, maximo, invalido):
    assert tempo_estimado_invalido(minimo, maximo) is invalido


# ------------------------------------------------------------------ LojaCreate


def test_create_limpa_cnpj_e_usa_padroes(dados):
    loja = LojaCreate(**dados)

    assert loja.cpf_cnpj == CNPJ_VALIDO
    assert "taxa_entrega" not in loja.model_dump()
    assert loja.categoria is None
    assert loja.descricao is None
    assert loja.url_imagem is None


def test_create_aceita_cnpj_alfanumerico(dados):
    # Formato novo da Receita (a partir de 2026): letras nas 12 primeiras posições.
    assert LojaCreate(**{**dados, "cpf_cnpj": "12.abc.345/01de-35"}).cpf_cnpj == "12ABC34501DE35"


@pytest.mark.parametrize(
    "cnpj", ["11.111.111/1111-11", "11222333000182", "1122233300018", "52998224725"]
)
def test_create_rejeita_cnpj_invalido(dados, cnpj):
    with pytest.raises(ValidationError, match="CNPJ inválido"):
        LojaCreate(**{**dados, "cpf_cnpj": cnpj})


@pytest.mark.parametrize("url", ["http://img.exemplo.com/a.png", "https://exemplo.com"])
def test_create_aceita_url_http_e_https(dados, url):
    assert LojaCreate(**{**dados, "url_imagem": url}).url_imagem == url


@pytest.mark.parametrize("url", ["imagem.png", "ftp://exemplo.com/a.png", "javascript:alert(1)"])
def test_create_rejeita_url_invalida(dados, url):
    with pytest.raises(ValidationError, match="URL inválida"):
        LojaCreate(**{**dados, "url_imagem": url})


def test_create_rejeita_tempo_maximo_menor_que_minimo(dados):
    with pytest.raises(ValidationError, match=MENSAGEM_TEMPO_ESTIMADO):
        LojaCreate(**{**dados, "tempo_estimado_min": 40, "tempo_estimado_max": 20})


# ------------------------------------------------------------ LojaPerfilUpdate


@pytest.mark.parametrize("campo", ["nome", "email", "telefone", "razao_social"])
def test_perfil_update_nao_aceita_null(campo):
    with pytest.raises(ValidationError, match="Não pode ser nulo"):
        LojaPerfilUpdate(**{campo: None})


def test_perfil_update_vazio_nao_marca_nada():
    assert LojaPerfilUpdate().model_dump(exclude_unset=True) == {}


# ------------------------------------------------------- LojaInformacoesUpdate


@pytest.mark.parametrize("campo", ["categoria", "taxa_entrega", "endereco"])
def test_informacoes_update_nao_aceita_null_nos_obrigatorios(campo):
    with pytest.raises(ValidationError, match="Não pode ser nulo"):
        LojaInformacoesUpdate(**{campo: None})


@pytest.mark.parametrize(
    "campo", ["descricao", "url_imagem", "tempo_estimado_min", "tempo_estimado_max"]
)
def test_informacoes_update_aceita_null_para_apagar(campo):
    assert LojaInformacoesUpdate(**{campo: None}).model_dump(exclude_unset=True) == {campo: None}


def test_informacoes_update_valida_url():
    with pytest.raises(ValidationError, match="URL inválida"):
        LojaInformacoesUpdate(url_imagem="sem-esquema")


# --------------------------------------------------------------------- Horario


def test_horario_que_passa_da_meia_noite_e_valido():
    h = Horario(**horario("SABADO", "18:00", "02:00"))

    assert (h.abre, h.fecha) == (time(18), time(2))


def test_horario_rejeita_abrir_e_fechar_na_mesma_hora():
    with pytest.raises(ValidationError, match="não podem ser iguais"):
        Horario(**horario("SEXTA", "18:00", "18:00"))


# -------------------------------------------------------------- HorariosUpdate


@pytest.mark.parametrize(
    "horarios",
    [
        [],
        [horario("SEXTA", "11:00", "14:00"), horario("SEXTA", "18:00", "23:00")],
        # Fechar às 14:00 e reabrir às 14:00 não é sobreposição.
        [horario("SEXTA", "11:00", "14:00"), horario("SEXTA", "14:00", "16:00")],
        # Fora de ordem: o schema ordena por horário antes de comparar.
        [horario("SEXTA", "18:00", "23:00"), horario("SEXTA", "11:00", "14:00")],
        # Dias diferentes podem repetir o mesmo horário.
        [horario("SEXTA", "18:00", "02:00"), horario("SABADO", "18:00", "02:00")],
        # Passa da meia-noite como último intervalo do dia.
        [horario("SABADO", "11:00", "14:00"), horario("SABADO", "18:00", "02:00")],
    ],
    ids=["vazia", "almoco-e-jantar", "encostados", "fora-de-ordem", "dias-diferentes", "madrugada-por-ultimo"],
)
def test_horarios_validos(horarios):
    assert len(HorariosUpdate(horarios=horarios).horarios) == len(horarios)


@pytest.mark.parametrize(
    "horarios, dia",
    [
        ([horario("SEXTA", "11:00", "15:00"), horario("SEXTA", "14:00", "18:00")], "SEXTA"),
        ([horario("DOMINGO", "11:00", "15:00"), horario("DOMINGO", "11:00", "13:00")], "DOMINGO"),
        # Um intervalo que passa da meia-noite ocupa o resto do dia.
        ([horario("SABADO", "18:00", "02:00"), horario("SABADO", "20:00", "23:00")], "SABADO"),
    ],
    ids=["cruzados", "mesmo-inicio", "depois-da-madrugada"],
)
def test_horarios_sobrepostos_no_mesmo_dia(horarios, dia):
    with pytest.raises(ValidationError, match=f"Há horários sobrepostos em {dia}"):
        HorariosUpdate(horarios=horarios)


def test_horarios_aceita_no_maximo_50():
    # 7 dias x 8 intervalos = 56.
    horarios = [horario(dia.value, f"{h:02d}:00", f"{h:02d}:30") for dia in DiaSemana for h in range(8)]
    assert len(HorariosUpdate(horarios=horarios[:50]).horarios) == 50

    with pytest.raises(ValidationError):
        HorariosUpdate(horarios=horarios)
