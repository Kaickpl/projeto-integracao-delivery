from uuid import uuid4

import pytest

from src.core.exceptions import (
    AcaoNaoPermitida,
    DadoDuplicado,
    DadosInvalidos,
    PerfilNaoEncontrado,
)
from src.core.permissoes import usuario_autenticado
from src.modules.loja.schemas import MENSAGEM_TEMPO_ESTIMADO
from src.modules.perfil_usuario.horario_funcionamento import DiaSemana
from src.modules.perfil_usuario.loja import CategoriaLoja, StatusFuncionamento
from tests.modules.loja.conftest import CNPJ_VALIDO, admin

CAMPOS_DE_CONTATO = ("cpf_cnpj", "email", "telefone")


def cadastrar(client, corpo, chave=None):
    return client.post(
        "/lojas", json=corpo, headers={"Idempotency-Key": str(chave or uuid4())}
    )


# --------------------------------------------------------------- POST /lojas


def test_cadastrar_retorna_201(client, instalar, loja_payload, loja_create_payload):
    falso = instalar("cadastrar_loja", loja_payload)
    chave = uuid4()

    resposta = cadastrar(client, loja_create_payload, chave)

    assert resposta.status_code == 201
    assert resposta.json() == loja_payload
    (_db, _dados, chave_recebida), _ = falso.chamadas[0]
    assert chave_recebida == chave


def test_cadastrar_normaliza_cnpj_e_endereco(client, instalar, loja_payload, loja_create_payload):
    falso = instalar("cadastrar_loja", loja_payload)

    cadastrar(client, loja_create_payload)

    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.cpf_cnpj == CNPJ_VALIDO
    assert dados.endereco.cep == "55290000"
    assert dados.endereco.uf == "PE"
    # Opcionais ficam com o padrão.
    assert dados.categoria is None
    assert dados.taxa_entrega == 0


def test_cadastrar_nao_exige_token(app, client, instalar, loja_payload, loja_create_payload):
    instalar("cadastrar_loja", loja_payload)
    app.dependency_overrides.pop(usuario_autenticado)

    assert cadastrar(client, loja_create_payload).status_code == 201


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "abc"}])
def test_cadastrar_exige_idempotency_key_uuid(client, instalar, loja_create_payload, headers):
    falso = instalar("cadastrar_loja")

    resposta = client.post("/lojas", json=loja_create_payload, headers=headers)

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "alteracao, mensagem",
    [
        ({"cpf_cnpj": "11.222.333/0001-82"}, "cpf_cnpj: CNPJ inválido"),
        ({"cpf_cnpj": "529.982.247-25"}, "cpf_cnpj: CNPJ inválido"),  # CPF não serve
        ({"url_imagem": "imagem.png"}, "url_imagem: URL inválida"),
        ({"tempo_estimado_min": 50, "tempo_estimado_max": 30}, MENSAGEM_TEMPO_ESTIMADO),
        ({"tempo_estimado_min": 0}, "tempo_estimado_min: "),
        ({"taxa_entrega": -1}, "taxa_entrega: "),
        ({"categoria": "SORVETERIA"}, "categoria: "),
        ({"razao_social": "Z"}, "razao_social: "),
        ({"descricao": "x" * 501}, "descricao: "),
        ({"endereco": {}}, "endereco."),
        ({"email": "nao-e-email"}, "email: "),
        ({"senha": "123"}, "senha: "),
    ],
    ids=[
        "cnpj-digito-errado",
        "cpf-no-lugar-do-cnpj",
        "url-sem-esquema",
        "tempo-max-menor-que-min",
        "tempo-zero",
        "taxa-negativa",
        "categoria-desconhecida",
        "razao-social-curta",
        "descricao-longa",
        "endereco-vazio",
        "email-invalido",
        "senha-curta",
    ],
)
def test_cadastrar_rejeita_dados_invalidos(client, instalar, loja_create_payload, alteracao, mensagem):
    falso = instalar("cadastrar_loja")
    loja_create_payload.update(alteracao)

    resposta = cadastrar(client, loja_create_payload)

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith(mensagem)
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "campo", ["nome", "cpf_cnpj", "email", "senha", "telefone", "razao_social", "endereco"]
)
def test_cadastrar_rejeita_campo_obrigatorio_ausente(client, instalar, loja_create_payload, campo):
    falso = instalar("cadastrar_loja")
    del loja_create_payload[campo]

    assert cadastrar(client, loja_create_payload).status_code == 422
    assert falso.chamadas == []


def test_cadastrar_duplicado_retorna_409(client, instalar, loja_create_payload):
    instalar("cadastrar_loja", erro=DadoDuplicado("CPF/CNPJ já cadastrado"))

    resposta = cadastrar(client, loja_create_payload)

    assert resposta.status_code == 409
    assert resposta.json() == {"erro": True, "mensagem": "CPF/CNPJ já cadastrado"}


# ---------------------------------------------------------------- GET /lojas


def test_buscar_lojas_sem_filtros(client, instalar, loja_payload):
    falso = instalar("buscar_lojas", [loja_payload])

    resposta = client.get("/lojas")

    assert resposta.status_code == 200
    (_db, *argumentos), _ = falso.chamadas[0]
    assert argumentos == [None, None, None, None, None, 0, 50]


def test_buscar_lojas_repassa_todos_os_filtros(client, instalar):
    falso = instalar("buscar_lojas", [])

    client.get(
        "/lojas",
        params={
            "nome": "pizza",
            "categoria": "PIZZARIA",
            "status_funcionamento": "ABERTO",
            "cidade": "Garanhuns",
            "bairro": "Centro",
            "skip": 10,
            "limit": 20,
        },
    )

    (_db, *argumentos), _ = falso.chamadas[0]
    assert argumentos == [
        "pizza",
        CategoriaLoja.PIZZARIA,
        StatusFuncionamento.ABERTO,
        "Garanhuns",
        "Centro",
        10,
        20,
    ]


def test_vitrine_nao_expoe_cnpj_email_nem_telefone(client, instalar, loja_payload):
    instalar("buscar_lojas", [loja_payload])

    [loja] = client.get("/lojas").json()

    for campo in CAMPOS_DE_CONTATO:
        assert campo not in loja
    assert loja["nome"] == loja_payload["nome"]
    assert loja["endereco"]["cidade"] == "Garanhuns"


@pytest.mark.parametrize(
    "params",
    [
        {"nome": ""},
        {"nome": "x" * 151},
        {"categoria": "SORVETERIA"},
        {"status_funcionamento": "LOTADO"},
        {"cidade": ""},
        {"bairro": "x" * 101},
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
    ],
)
def test_buscar_lojas_valida_filtros(client, instalar, params):
    falso = instalar("buscar_lojas", [])

    assert client.get("/lojas", params=params).status_code == 422
    assert falso.chamadas == []


# ----------------------------------------------- GET /lojas/{id} e /perfil


def test_buscar_loja_publica_esconde_contato(client, instalar, conta_id, loja_payload):
    falso = instalar("buscar_loja", loja_payload)

    resposta = client.get(f"/lojas/{conta_id}")

    assert resposta.status_code == 200
    for campo in CAMPOS_DE_CONTATO:
        assert campo not in resposta.json()
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_perfil_completo_mostra_contato(client, instalar, conta_id, loja_payload):
    instalar("buscar_loja", loja_payload)

    resposta = client.get(f"/lojas/{conta_id}/perfil")

    assert resposta.status_code == 200
    assert resposta.json() == loja_payload


@pytest.mark.parametrize("sufixo", ["", "/perfil", "/horarios"])
def test_loja_inexistente_retorna_404(app, client, instalar, sufixo):
    erro = PerfilNaoEncontrado("Loja não encontrada")
    instalar("buscar_loja", erro=erro)
    instalar("listar_horarios", erro=erro)
    app.dependency_overrides[usuario_autenticado] = admin

    resposta = client.get(f"/lojas/{uuid4()}{sufixo}")

    assert resposta.status_code == 404
    assert resposta.json() == {"erro": True, "mensagem": "Loja não encontrada"}


def test_id_que_nao_e_uuid_retorna_422(client, instalar):
    falso = instalar("buscar_loja")

    resposta = client.get("/lojas/nao-e-uuid")

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith("loja_id: ")
    assert falso.chamadas == []


# -------------------------------------------------------- PATCH /lojas/{id}


def test_editar_perfil_so_marca_campos_enviados(client, instalar, conta_id, loja_payload):
    falso = instalar("atualizar_perfil", loja_payload)

    resposta = client.patch(
        f"/lojas/{conta_id}", json={"nome": "Pizzaria Nova", "razao_social": "Nova LTDA"}
    )

    assert resposta.status_code == 200
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert dados.model_dump(exclude_unset=True) == {
        "nome": "Pizzaria Nova",
        "razao_social": "Nova LTDA",
    }


def test_editar_perfil_ignora_cnpj_senha_e_status(client, instalar, conta_id, loja_payload):
    falso = instalar("atualizar_perfil", loja_payload)

    client.patch(
        f"/lojas/{conta_id}",
        json={"cpf_cnpj": CNPJ_VALIDO, "senha": "nova", "status": "ATIVO", "descricao": "x"},
    )

    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {}


@pytest.mark.parametrize(
    "corpo",
    [{"nome": None}, {"email": None}, {"telefone": None}, {"razao_social": None}, {"nome": "Z"}],
)
def test_editar_perfil_rejeita_valores_invalidos(client, instalar, conta_id, corpo):
    falso = instalar("atualizar_perfil")

    assert client.patch(f"/lojas/{conta_id}", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_editar_perfil_com_email_repetido_retorna_409(client, instalar, conta_id):
    instalar("atualizar_perfil", erro=DadoDuplicado("E-mail já cadastrado"))

    resposta = client.patch(f"/lojas/{conta_id}", json={"email": "outro@exemplo.com"})

    assert resposta.status_code == 409
    assert resposta.json()["mensagem"] == "E-mail já cadastrado"


# -------------------------------------------- PATCH /lojas/{id}/informacoes


def test_editar_informacoes_repassa_endereco_parcial(client, instalar, conta_id, loja_payload):
    falso = instalar("atualizar_informacoes", loja_payload)

    resposta = client.patch(
        f"/lojas/{conta_id}/informacoes",
        json={"taxa_entrega": 0, "endereco": {"numero": "200", "uf": "pb"}},
    )

    assert resposta.status_code == 200
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert dados.model_dump(exclude_unset=True) == {
        "taxa_entrega": 0,
        "endereco": {"numero": "200", "uf": "PB"},
    }


def test_editar_informacoes_aceita_apagar_descricao_imagem_e_tempos(
    client, instalar, conta_id, loja_payload
):
    falso = instalar("atualizar_informacoes", loja_payload)
    corpo = {"descricao": None, "url_imagem": None, "tempo_estimado_min": None, "tempo_estimado_max": None}

    assert client.patch(f"/lojas/{conta_id}/informacoes", json=corpo).status_code == 200
    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == corpo


@pytest.mark.parametrize(
    "corpo",
    [
        {"categoria": None},
        {"taxa_entrega": None},
        {"endereco": None},
        {"taxa_entrega": -10},
        {"url_imagem": "ftp://img.exemplo.com/a.png"},
        {"endereco": {"cep": "123"}},
        {"endereco": {"cidade": None}},
    ],
)
def test_editar_informacoes_rejeita_valores_invalidos(client, instalar, conta_id, corpo):
    falso = instalar("atualizar_informacoes")

    assert client.patch(f"/lojas/{conta_id}/informacoes", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_editar_informacoes_com_tempo_incoerente_retorna_422(client, instalar, conta_id):
    instalar("atualizar_informacoes", erro=DadosInvalidos(MENSAGEM_TEMPO_ESTIMADO))

    resposta = client.patch(f"/lojas/{conta_id}/informacoes", json={"tempo_estimado_max": 10})

    assert resposta.status_code == 422
    assert resposta.json() == {"erro": True, "mensagem": MENSAGEM_TEMPO_ESTIMADO}


# ------------------------------------------------- /lojas/{id}/horarios


def test_listar_horarios(client, instalar, conta_id, horarios_payload):
    falso = instalar("listar_horarios", horarios_payload)

    resposta = client.get(f"/lojas/{conta_id}/horarios")

    assert resposta.status_code == 200
    assert resposta.json() == horarios_payload
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_definir_horarios(client, instalar, conta_id, horarios_payload):
    falso = instalar("definir_horarios", horarios_payload)

    resposta = client.put(f"/lojas/{conta_id}/horarios", json={"horarios": horarios_payload})

    assert resposta.status_code == 200
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert [h.dia_semana for h in dados.horarios] == [
        DiaSemana.SEXTA,
        DiaSemana.SEXTA,
        DiaSemana.SABADO,
    ]


def test_lista_vazia_apaga_todos_os_horarios(client, instalar, conta_id):
    falso = instalar("definir_horarios", [])

    resposta = client.put(f"/lojas/{conta_id}/horarios", json={"horarios": []})

    assert resposta.status_code == 200
    assert resposta.json() == []
    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.horarios == []


@pytest.mark.parametrize(
    "horarios, mensagem",
    [
        (
            [{"dia_semana": "SEXTA", "abre": "18:00", "fecha": "18:00"}],
            "horarios.0: O horário de abrir e o de fechar não podem ser iguais",
        ),
        (
            [
                {"dia_semana": "SEXTA", "abre": "11:00", "fecha": "15:00"},
                {"dia_semana": "SEXTA", "abre": "14:00", "fecha": "18:00"},
            ],
            "Há horários sobrepostos em SEXTA",
        ),
        ([{"dia_semana": "FERIADO", "abre": "11:00", "fecha": "15:00"}], "horarios.0.dia_semana: "),
        ([{"dia_semana": "SEXTA", "abre": "25:00", "fecha": "15:00"}], "horarios.0.abre: "),
        ([{"dia_semana": "SEXTA", "abre": "10:00", "fecha": "11:00"}] * 51, "horarios: "),
    ],
    ids=["abre-igual-fecha", "sobreposto", "dia-invalido", "hora-invalida", "mais-de-50"],
)
def test_definir_horarios_rejeita_invalidos(client, instalar, conta_id, horarios, mensagem):
    falso = instalar("definir_horarios")

    resposta = client.put(f"/lojas/{conta_id}/horarios", json={"horarios": horarios})

    assert resposta.status_code == 422
    assert resposta.json()["mensagem"].startswith(mensagem)
    assert falso.chamadas == []


# ------------------------------------------------- PATCH /lojas/{id}/status


def test_abrir_a_loja(client, instalar, conta_id, loja_payload):
    falso = instalar("alterar_status_funcionamento", {**loja_payload, "status_funcionamento": "ABERTO"})

    resposta = client.patch(f"/lojas/{conta_id}/status", json={"status_funcionamento": "ABERTO"})

    assert resposta.status_code == 200
    assert resposta.json()["status_funcionamento"] == "ABERTO"
    (_db, id_recebido, status), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert status == StatusFuncionamento.ABERTO


@pytest.mark.parametrize("corpo", [{}, {"status_funcionamento": "LOTADO"}])
def test_alterar_status_valida_o_corpo(client, instalar, conta_id, corpo):
    falso = instalar("alterar_status_funcionamento")

    assert client.patch(f"/lojas/{conta_id}/status", json=corpo).status_code == 422
    assert falso.chamadas == []


def test_loja_suspensa_nao_abre(client, instalar, conta_id):
    instalar(
        "alterar_status_funcionamento",
        erro=AcaoNaoPermitida("Só lojas com a conta ativa podem abrir"),
    )

    resposta = client.patch(f"/lojas/{conta_id}/status", json={"status_funcionamento": "ABERTO"})

    assert resposta.status_code == 409
    assert resposta.json() == {"erro": True, "mensagem": "Só lojas com a conta ativa podem abrir"}


# ------------------------------------------------------- DELETE /lojas/{id}


def test_remover_retorna_204_sem_corpo(client, instalar, conta_id):
    falso = instalar("remover_loja")

    resposta = client.delete(f"/lojas/{conta_id}")

    assert resposta.status_code == 204
    assert resposta.content == b""
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_remover_loja_aberta_retorna_409(client, instalar, conta_id):
    instalar("remover_loja", erro=AcaoNaoPermitida("Feche a loja antes de apagar a conta"))

    resposta = client.delete(f"/lojas/{conta_id}")

    assert resposta.status_code == 409
    assert resposta.json() == {"erro": True, "mensagem": "Feche a loja antes de apagar a conta"}
