from uuid import uuid4

import pytest

from src.core.exceptions import (
    AcaoNaoPermitida,
    DadoDuplicado,
    DadosInvalidos,
    PerfilNaoEncontrado,
)
from src.core.permissoes import usuario_autenticado
from src.modules.entregador.schemas import MENSAGEM_VEICULO_SEM_DOCUMENTOS
from src.modules.perfil_usuario.entregador import StatusEntregador, TipoVeiculo
from tests.modules.entregador.conftest import CNH_VALIDA, CPF_VALIDO, admin


def cadastrar(client, corpo, chave=None):
    return client.post(
        "/entregadores", json=corpo, headers={"Idempotency-Key": str(chave or uuid4())}
    )


def logar_admin(app):
    app.dependency_overrides[usuario_autenticado] = admin


# --------------------------------------------------------- POST /entregadores


def test_cadastrar_retorna_201(client, instalar, entregador_payload, entregador_create_payload):
    falso = instalar("cadastrar_entregador", entregador_payload)
    chave = uuid4()

    resposta = cadastrar(client, entregador_create_payload, chave)

    assert resposta.status_code == 201
    assert resposta.json() == entregador_payload
    (_db, _dados, chave_recebida), _ = falso.chamadas[0]
    assert chave_recebida == chave


def test_cadastrar_normaliza_cpf_placa_e_cnh(
    client, instalar, entregador_payload, entregador_create_payload
):
    falso = instalar("cadastrar_entregador", entregador_payload)

    cadastrar(client, entregador_create_payload)

    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.cpf_cnpj == CPF_VALIDO
    assert dados.placa == "ABC1D23"
    assert dados.cnh == CNH_VALIDA
    assert dados.tipo_veiculo == TipoVeiculo.MOTO


def test_cadastrar_bicicleta_sem_placa_e_cnh(
    client, instalar, entregador_payload, entregador_create_payload
):
    falso = instalar("cadastrar_entregador", entregador_payload)
    entregador_create_payload.update(tipo_veiculo="BICICLETA", placa=None, cnh=None)

    resposta = cadastrar(client, entregador_create_payload)

    assert resposta.status_code == 201
    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.placa is None
    assert dados.cnh is None


def test_cadastrar_nao_exige_token(
    app, client, instalar, entregador_payload, entregador_create_payload
):
    instalar("cadastrar_entregador", entregador_payload)
    app.dependency_overrides.pop(usuario_autenticado)

    assert cadastrar(client, entregador_create_payload).status_code == 201


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "abc"}])
def test_cadastrar_exige_idempotency_key_uuid(client, instalar, entregador_create_payload, headers):
    falso = instalar("cadastrar_entregador")

    resposta = client.post("/entregadores", json=entregador_create_payload, headers=headers)

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "alteracao, mensagem",
    [
        ({"cpf_cnpj": "111.111.111-11"}, "cpf_cnpj: CPF inválido"),
        ({"cpf_cnpj": "11222333000181"}, "cpf_cnpj: CPF inválido"),  # CNPJ não serve
        ({"placa": "AB12345"}, "placa: Placa inválida (use ABC1234 ou ABC1D23)"),
        ({"cnh": "12345678901"}, "cnh: CNH inválida"),
        ({"placa": None}, MENSAGEM_VEICULO_SEM_DOCUMENTOS),
        ({"tipo_veiculo": "CARRO", "cnh": None}, MENSAGEM_VEICULO_SEM_DOCUMENTOS),
        ({"tipo_veiculo": "PATINETE"}, "tipo_veiculo: "),
        ({"data_nascimento": "2015-01-01"}, "data_nascimento: É preciso ter pelo menos 18 anos"),
        ({"email": "nao-e-email"}, "email: "),
        ({"senha": "123"}, "senha: "),
        ({"nome": "J"}, "nome: "),
        ({"telefone": "123"}, "telefone: "),
    ],
    ids=[
        "cpf-invalido",
        "cnpj-no-lugar-do-cpf",
        "placa-invalida",
        "cnh-digito-errado",
        "moto-sem-placa",
        "carro-sem-cnh",
        "veiculo-desconhecido",
        "menor-de-idade",
        "email-invalido",
        "senha-curta",
        "nome-curto",
        "telefone-curto",
    ],
)
def test_cadastrar_rejeita_dados_invalidos(
    client, instalar, entregador_create_payload, alteracao, mensagem
):
    falso = instalar("cadastrar_entregador")
    entregador_create_payload.update(alteracao)

    resposta = cadastrar(client, entregador_create_payload)

    assert resposta.status_code == 422
    assert resposta.json()["erro"] is True
    assert resposta.json()["mensagem"].startswith(mensagem)
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "campo",
    ["nome", "cpf_cnpj", "data_nascimento", "email", "senha", "telefone", "tipo_veiculo"],
)
def test_cadastrar_rejeita_campo_obrigatorio_ausente(
    client, instalar, entregador_create_payload, campo
):
    falso = instalar("cadastrar_entregador")
    del entregador_create_payload[campo]

    assert cadastrar(client, entregador_create_payload).status_code == 422
    assert falso.chamadas == []


def test_cadastrar_duplicado_retorna_409(client, instalar, entregador_create_payload):
    instalar("cadastrar_entregador", erro=DadoDuplicado("Placa já cadastrada"))

    resposta = cadastrar(client, entregador_create_payload)

    assert resposta.status_code == 409
    assert resposta.json() == {"erro": True, "mensagem": "Placa já cadastrada"}


def test_resposta_nao_expoe_senha_nem_dados_internos(
    client, instalar, entregador_payload, entregador_create_payload
):
    instalar(
        "cadastrar_entregador",
        {**entregador_payload, "senha": "segredo", "chave_idempotencia": str(uuid4())},
    )

    corpo = cadastrar(client, entregador_create_payload).json()

    assert "senha" not in corpo
    assert "chave_idempotencia" not in corpo


# ----------------------------------------------------------- GET /entregadores


def test_listar_usa_paginacao_padrao(app, client, instalar, entregador_payload):
    logar_admin(app)
    falso = instalar("listar_entregadores", [entregador_payload])

    resposta = client.get("/entregadores")

    assert resposta.status_code == 200
    assert resposta.json() == [entregador_payload]
    (_db,), kwargs = falso.chamadas[0]
    assert kwargs == {"skip": 0, "limit": 50}


def test_listar_repassa_paginacao(app, client, instalar):
    logar_admin(app)
    falso = instalar("listar_entregadores", [])

    client.get("/entregadores", params={"skip": 20, "limit": 10})

    assert falso.chamadas[0][1] == {"skip": 20, "limit": 10}


@pytest.mark.parametrize("params", [{"skip": -1}, {"limit": 0}, {"limit": 101}])
def test_listar_valida_paginacao(app, client, instalar, params):
    logar_admin(app)
    falso = instalar("listar_entregadores", [])

    assert client.get("/entregadores", params=params).status_code == 422
    assert falso.chamadas == []


def test_listar_por_status_repassa_o_status(app, client, instalar, entregador_payload):
    logar_admin(app)
    falso = instalar("listar_entregadores", [entregador_payload])

    resposta = client.get("/entregadores/status/DISPONIVEL", params={"skip": 5, "limit": 3})

    assert resposta.status_code == 200
    (_db, status, skip, limit), _ = falso.chamadas[0]
    assert status == StatusEntregador.DISPONIVEL
    assert (skip, limit) == (5, 3)


def test_listar_por_status_invalido_retorna_422(app, client, instalar):
    logar_admin(app)
    falso = instalar("listar_entregadores", [])

    resposta = client.get("/entregadores/status/DORMINDO")

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith("status_entregador: ")
    assert falso.chamadas == []


# ------------------------------------------------------ GET /entregadores/{id}


def test_buscar_retorna_200(client, instalar, conta_id, entregador_payload):
    falso = instalar("buscar_entregador", entregador_payload)

    resposta = client.get(f"/entregadores/{conta_id}")

    assert resposta.status_code == 200
    assert resposta.json() == entregador_payload
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_buscar_inexistente_retorna_404(app, client, instalar):
    logar_admin(app)
    instalar("buscar_entregador", erro=PerfilNaoEncontrado("Entregador não encontrado"))

    resposta = client.get(f"/entregadores/{uuid4()}")

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Entregador não encontrado"}


# ---------------------------------------------------- PATCH /entregadores/{id}


def test_atualizar_retorna_200_e_so_marca_campos_enviados(
    client, instalar, conta_id, entregador_payload
):
    falso = instalar("atualizar_entregador", entregador_payload)

    resposta = client.patch(
        f"/entregadores/{conta_id}", json={"telefone": "81977776666", "placa": "xyz-9876"}
    )

    assert resposta.status_code == 200
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert dados.model_dump(exclude_unset=True) == {
        "telefone": "81977776666",
        "placa": "XYZ9876",
    }


def test_atualizar_ignora_cpf_senha_e_status(client, instalar, conta_id, entregador_payload):
    falso = instalar("atualizar_entregador", entregador_payload)

    client.patch(
        f"/entregadores/{conta_id}",
        json={"cpf_cnpj": CPF_VALIDO, "senha": "nova", "status": "ATIVO", "status_entregador": "OCUPADO"},
    )

    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {}


def test_atualizar_aceita_placa_e_cnh_nulas(client, instalar, conta_id, entregador_payload):
    # Trocar para bicicleta e apagar os documentos; a regra do veículo fica no service.
    falso = instalar("atualizar_entregador", entregador_payload)

    resposta = client.patch(
        f"/entregadores/{conta_id}",
        json={"tipo_veiculo": "BICICLETA", "placa": None, "cnh": None},
    )

    assert resposta.status_code == 200
    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {
        "tipo_veiculo": TipoVeiculo.BICICLETA,
        "placa": None,
        "cnh": None,
    }


@pytest.mark.parametrize(
    "corpo",
    [
        {"nome": None},
        {"email": None},
        {"telefone": None},
        {"tipo_veiculo": None},
        {"nome": "J"},
        {"placa": "1234ABC"},
        {"cnh": "00000000000"},
    ],
)
def test_atualizar_rejeita_valores_invalidos(client, instalar, conta_id, corpo):
    falso = instalar("atualizar_entregador")

    assert client.patch(f"/entregadores/{conta_id}", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_atualizar_veiculo_sem_documentos_retorna_422(client, instalar, conta_id):
    instalar("atualizar_entregador", erro=DadosInvalidos(MENSAGEM_VEICULO_SEM_DOCUMENTOS))

    resposta = client.patch(f"/entregadores/{conta_id}", json={"placa": None})

    assert resposta.status_code == 422
    assert resposta.json() == {"erro": True, "mensagem": MENSAGEM_VEICULO_SEM_DOCUMENTOS}


# --------------------------------------------- PATCH /entregadores/{id}/status


def test_alterar_status_retorna_200(client, instalar, conta_id, entregador_payload):
    falso = instalar(
        "alterar_status_entregador", {**entregador_payload, "status_entregador": "DISPONIVEL"}
    )

    resposta = client.patch(
        f"/entregadores/{conta_id}/status", json={"status_entregador": "DISPONIVEL"}
    )

    assert resposta.status_code == 200
    assert resposta.json()["status_entregador"] == "DISPONIVEL"
    (_db, id_recebido, status), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert status == StatusEntregador.DISPONIVEL


@pytest.mark.parametrize("corpo", [{}, {"status_entregador": "DORMINDO"}])
def test_alterar_status_valida_o_corpo(client, instalar, conta_id, corpo):
    falso = instalar("alterar_status_entregador")

    assert client.patch(f"/entregadores/{conta_id}/status", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_alterar_status_com_conta_suspensa_retorna_409(client, instalar, conta_id):
    instalar(
        "alterar_status_entregador",
        erro=AcaoNaoPermitida("Só entregadores com a conta ativa podem ficar disponíveis ou ocupados"),
    )

    resposta = client.patch(
        f"/entregadores/{conta_id}/status", json={"status_entregador": "DISPONIVEL"}
    )

    assert resposta.status_code == 409
    assert resposta.json()["mensagem"].startswith("Só entregadores com a conta ativa")


# --------------------------------------------------- DELETE /entregadores/{id}


def test_remover_retorna_204_sem_corpo(client, instalar, conta_id):
    falso = instalar("remover_entregador")

    resposta = client.delete(f"/entregadores/{conta_id}")

    assert resposta.status_code == 204
    assert resposta.content == b""
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_remover_durante_entrega_retorna_409(client, instalar, conta_id):
    instalar(
        "remover_entregador",
        erro=AcaoNaoPermitida("Não é possível apagar a conta durante uma entrega"),
    )

    resposta = client.delete(f"/entregadores/{conta_id}")

    assert resposta.status_code == 409
    assert resposta.json() == {
        "erro": True,
        "mensagem": "Não é possível apagar a conta durante uma entrega",
    }
