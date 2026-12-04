import httpx
import pytest

from src.core.exceptions import CepNaoEncontrado, DadosInvalidos, ServicoIndisponivel
from src.modules.endereco import service
from tests.modules.endereco.conftest import RespostaFalsa


def test_consulta_devolve_endereco_normalizado(viacep, resposta_viacep):
    viacep["resposta"] = RespostaFalsa(200, resposta_viacep)

    resultado = service.consultar_cep("55290000")

    assert resultado == {
        "cep": "55290000",
        "logradouro": "Rua das Flores",
        "bairro": "Centro",
        "cidade": "Garanhuns",
        "uf": "PE",
    }


def test_consulta_limpa_a_pontuacao_do_cep(viacep, resposta_viacep):
    viacep["resposta"] = RespostaFalsa(200, resposta_viacep)

    resultado = service.consultar_cep("55.290-000")

    assert resultado["cep"] == "55290000"
    assert viacep["urls"] == ["https://viacep.teste/55290000/json/"]


def test_consulta_usa_o_timeout_configurado(viacep, resposta_viacep):
    viacep["resposta"] = RespostaFalsa(200, resposta_viacep)

    service.consultar_cep("55290000")

    assert viacep["kwargs_client"] == {"timeout": 3}


@pytest.mark.parametrize("campo", ["logradouro", "bairro"])
@pytest.mark.parametrize("vazio", ["", None])
def test_cep_unico_devolve_none_para_campos_vazios(viacep, resposta_viacep, campo, vazio):
    resposta_viacep[campo] = vazio
    viacep["resposta"] = RespostaFalsa(200, resposta_viacep)

    resultado = service.consultar_cep("55290000")

    assert resultado[campo] is None


def test_cep_inexistente_levanta_cep_nao_encontrado(viacep):
    viacep["resposta"] = RespostaFalsa(200, {"erro": True})

    with pytest.raises(CepNaoEncontrado):
        service.consultar_cep("99999999")


@pytest.mark.parametrize("cep", ["123", "abcdefgh", "", "123456789"])
def test_cep_invalido_levanta_dados_invalidos_sem_chamar_viacep(viacep, cep):
    with pytest.raises(DadosInvalidos):
        service.consultar_cep(cep)

    assert viacep["urls"] == []


@pytest.mark.parametrize(
    "erro",
    [httpx.ConnectError("x"), httpx.ReadTimeout("x"), httpx.HTTPError("x")],
)
def test_viacep_fora_do_ar_levanta_servico_indisponivel(viacep, erro):
    viacep["erro"] = erro

    with pytest.raises(ServicoIndisponivel):
        service.consultar_cep("55290000")


@pytest.mark.parametrize("status", [400, 404, 500, 502, 503])
def test_viacep_com_status_de_erro_levanta_servico_indisponivel(viacep, status):
    viacep["resposta"] = RespostaFalsa(status)

    with pytest.raises(ServicoIndisponivel):
        service.consultar_cep("55290000")


def test_resposta_que_nao_e_json_levanta_servico_indisponivel(viacep):
    viacep["resposta"] = RespostaFalsa(200, json_invalido=True)

    with pytest.raises(ServicoIndisponivel):
        service.consultar_cep("55290000")


@pytest.mark.parametrize("corpo", [[], ["a"], "texto", 123, None])
def test_json_que_nao_e_objeto_levanta_servico_indisponivel(viacep, corpo):
    viacep["resposta"] = RespostaFalsa(200, corpo)

    with pytest.raises(ServicoIndisponivel):
        service.consultar_cep("55290000")


def test_servico_indisponivel_sempre_tem_mensagem(viacep):
    viacep["erro"] = httpx.ConnectError("x")

    with pytest.raises(ServicoIndisponivel) as erro:
        service.consultar_cep("55290000")

    assert erro.value.mensagem  # a mensagem padrão cobre se a constante estiver vazia
    assert erro.value.status_code == 503