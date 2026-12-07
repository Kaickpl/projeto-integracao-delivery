from uuid import uuid4

import pytest

from src.core.permissoes import usuario_autenticado
from src.modules.cliente import service


class ServicoFalso:
    def __init__(self, retorno=None):
        self.retorno = retorno
        self.chamadas = []

    def __call__(self, *args, **kwargs):
        self.chamadas.append((args, kwargs))
        return self.retorno


def instalar(monkeypatch, nome, retorno=None):
    falso = ServicoFalso(retorno)
    monkeypatch.setattr(service, nome, falso)
    return falso


def cadastrar(client, corpo, chave=None):
    return client.post(
        "/clientes", json=corpo, headers={"Idempotency-Key": str(chave or uuid4())}
    )


# ------------------------------------------------------------ POST /clientes


def test_cadastrar_retorna_201(client, monkeypatch, cliente_payload, cliente_create_payload):
    falso = instalar(monkeypatch, "cadastrar_cliente", cliente_payload)
    chave = uuid4()

    resposta = cadastrar(client, cliente_create_payload, chave)

    assert resposta.status_code == 201
    assert resposta.json()["id"] == cliente_payload["id"]
    assert resposta.json()["email"] == cliente_payload["email"]
    (_db, dados, chave_recebida), _ = falso.chamadas[0]
    assert chave_recebida == chave
    assert dados.endereco is None


def test_cadastrar_normaliza_cpf(client, monkeypatch, cliente_payload, cliente_create_payload):
    falso = instalar(monkeypatch, "cadastrar_cliente", cliente_payload)

    cadastrar(client, cliente_create_payload)

    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.cpf == "52998224725"


def test_cadastrar_aceita_endereco(
    client, monkeypatch, cliente_payload, cliente_create_payload, endereco_payload
):
    falso = instalar(monkeypatch, "cadastrar_cliente", cliente_payload)
    cliente_create_payload["endereco"] = endereco_payload

    resposta = cadastrar(client, cliente_create_payload)

    assert resposta.status_code == 201
    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.endereco is not None


def test_cadastrar_normaliza_cep_e_uf_do_endereco(
    client, monkeypatch, cliente_payload, cliente_create_payload, endereco_payload
):
    falso = instalar(monkeypatch, "cadastrar_cliente", cliente_payload)
    cliente_create_payload["endereco"] = endereco_payload

    cadastrar(client, cliente_create_payload)

    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.endereco.cep == "55290000"
    assert dados.endereco.uf == "PE"


def test_cadastrar_nao_exige_token(
    app, client, monkeypatch, cliente_payload, cliente_create_payload
):
    instalar(monkeypatch, "cadastrar_cliente", cliente_payload)
    app.dependency_overrides.pop(usuario_autenticado)  # sem usuário logado

    resposta = cadastrar(client, cliente_create_payload)

    assert resposta.status_code == 201


def test_cadastrar_exige_header_de_idempotencia(client, monkeypatch, cliente_create_payload):
    falso = instalar(monkeypatch, "cadastrar_cliente")

    resposta = client.post("/clientes", json=cliente_create_payload)

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_cadastrar_rejeita_idempotency_key_que_nao_e_uuid(
    client, monkeypatch, cliente_create_payload
):
    falso = instalar(monkeypatch, "cadastrar_cliente")

    resposta = client.post(
        "/clientes", json=cliente_create_payload, headers={"Idempotency-Key": "abc"}
    )

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("cpf", "11111111111"),
        ("email", "nao-e-email"),
        ("senha", "123"),
        ("senha", "x" * 31),
        ("nome", "A"),
        ("telefone", "123"),
        ("data_nascimento", "nao-e-data"),
        ("data_nascimento", "2020-01-01"),  # menor de 18 (remova se DataNascimento não validar)
        ("endereco", {}),
    ],
)
def test_cadastrar_rejeita_campo_invalido(
    client, monkeypatch, cliente_create_payload, campo, valor
):
    falso = instalar(monkeypatch, "cadastrar_cliente")
    cliente_create_payload[campo] = valor

    resposta = cadastrar(client, cliente_create_payload)

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "campo", ["nome", "cpf", "data_nascimento", "email", "senha", "telefone"]
)
def test_cadastrar_rejeita_campo_obrigatorio_ausente(
    client, monkeypatch, cliente_create_payload, campo
):
    falso = instalar(monkeypatch, "cadastrar_cliente")
    del cliente_create_payload[campo]

    resposta = cadastrar(client, cliente_create_payload)

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize(
    "campo, valor",
    [
        ("cep", "123"),
        ("uf", "XX"),  # se falhar, troque por outra sigla inexistente
        ("logradouro", "A"),
        ("numero", ""),
        ("numero", "12345678901"),
        ("bairro", "A"),
        ("cidade", "A"),
    ],
)
def test_cadastrar_rejeita_endereco_invalido(
    client, monkeypatch, cliente_create_payload, endereco_payload, campo, valor
):
    falso = instalar(monkeypatch, "cadastrar_cliente")
    endereco_payload[campo] = valor
    cliente_create_payload["endereco"] = endereco_payload

    resposta = cadastrar(client, cliente_create_payload)

    assert resposta.status_code == 422
    assert falso.chamadas == []


# ------------------------------------------------------ GET /clientes/{id}


def test_buscar_retorna_200(client, monkeypatch, conta_id, cliente_payload):
    falso = instalar(monkeypatch, "buscar_cliente", cliente_payload)

    resposta = client.get(f"/clientes/{conta_id}")

    assert resposta.status_code == 200
    assert resposta.json()["id"] == str(conta_id)
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id


def test_resposta_nao_expoe_campos_internos(client, monkeypatch, conta_id, cliente_payload):
    cliente_payload["senha"] = "segredo"
    cliente_payload["chave_idempotencia"] = str(uuid4())
    instalar(monkeypatch, "buscar_cliente", cliente_payload)

    corpo = client.get(f"/clientes/{conta_id}").json()

    assert "senha" not in corpo
    assert "chave_idempotencia" not in corpo


# ---------------------------------------------------- PATCH /clientes/{id}


def test_atualizar_retorna_200(client, monkeypatch, conta_id, cliente_payload):
    falso = instalar(monkeypatch, "atualizar_cliente", cliente_payload)

    resposta = client.patch(f"/clientes/{conta_id}", json={"nome": "Nome Novo"})

    assert resposta.status_code == 200
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == conta_id
    assert dados.nome == "Nome Novo"


def test_atualizar_so_marca_campos_enviados(client, monkeypatch, conta_id, cliente_payload):
    falso = instalar(monkeypatch, "atualizar_cliente", cliente_payload)

    client.patch(f"/clientes/{conta_id}", json={"telefone": "81988887777"})

    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {"telefone": "81988887777"}


def test_atualizar_aceita_endereco_novo(
    client, monkeypatch, conta_id, cliente_payload, endereco_payload
):
    falso = instalar(monkeypatch, "atualizar_cliente", cliente_payload)

    resposta = client.patch(f"/clientes/{conta_id}", json={"endereco": endereco_payload})

    assert resposta.status_code == 200
    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.endereco.uf == "PE"


def test_atualizar_endereco_null_remove_o_endereco(
    client, monkeypatch, conta_id, cliente_payload
):
    falso = instalar(monkeypatch, "atualizar_cliente", cliente_payload)

    resposta = client.patch(f"/clientes/{conta_id}", json={"endereco": None})

    assert resposta.status_code == 200
    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {"endereco": None}


def test_atualizar_ignora_email_cpf_e_status(client, monkeypatch, conta_id, cliente_payload):
    falso = instalar(monkeypatch, "atualizar_cliente", cliente_payload)

    client.patch(
        f"/clientes/{conta_id}",
        json={"email": "outro@exemplo.com", "cpf": "11111111111", "status": "SUSPENSO"},
    )

    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {}


@pytest.mark.parametrize("campo", ["nome", "telefone"])
def test_atualizar_rejeita_campo_nulo(client, monkeypatch, conta_id, campo):
    falso = instalar(monkeypatch, "atualizar_cliente")

    resposta = client.patch(f"/clientes/{conta_id}", json={campo: None})

    assert resposta.status_code == 422
    assert falso.chamadas == []


@pytest.mark.parametrize("corpo", [{"nome": "A"}, {"telefone": "123"}, {"endereco": {}}])
def test_atualizar_rejeita_valores_invalidos(client, monkeypatch, conta_id, corpo):
    falso = instalar(monkeypatch, "atualizar_cliente")

    resposta = client.patch(f"/clientes/{conta_id}", json=corpo)

    assert resposta.status_code == 422
    assert falso.chamadas == []


# --------------------------------------------------- DELETE /clientes/{id}


def test_remover_retorna_204_sem_corpo(client, monkeypatch, conta_id):
    falso = instalar(monkeypatch, "remover_cliente")

    resposta = client.delete(f"/clientes/{conta_id}")

    assert resposta.status_code == 204
    assert resposta.content == b""
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == conta_id