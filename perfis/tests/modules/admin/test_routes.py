from uuid import UUID, uuid4

import pytest

from src.modules.admin import router, service
from src.modules.perfil_usuario.perfil import StatusConta, TipoPerfil


class ServicoFalso:
    """Registra as chamadas e devolve um retorno configurável."""

    def __init__(self, retorno=None, erro=None):
        self.retorno = retorno
        self.erro = erro
        self.chamadas = []

    def __call__(self, *args, **kwargs):
        self.chamadas.append((args, kwargs))
        if self.erro:
            raise self.erro
        return self.retorno


def instalar(monkeypatch, nome, retorno=None, erro=None):
    falso = ServicoFalso(retorno, erro)
    monkeypatch.setattr(service, nome, falso)
    return falso


# ---------------------------------------------------------------- GET /admin/perfis


def test_listar_perfis_retorna_200_e_lista(client, monkeypatch, perfil_payload):
    falso = instalar(monkeypatch, "listar_perfis", [perfil_payload])

    resposta = client.get("/admin/perfis")

    assert resposta.status_code == 200
    assert resposta.json() == [perfil_payload]
    assert len(falso.chamadas) == 1


def test_listar_perfis_usa_paginacao_padrao(client, monkeypatch):
    falso = instalar(monkeypatch, "listar_perfis", [])

    client.get("/admin/perfis")

    (_db, tipo, status, skip, limit), _ = falso.chamadas[0]
    assert tipo is None
    assert status is None
    assert skip == 0
    assert limit == 50


def test_listar_perfis_repassa_filtros_e_paginacao(client, monkeypatch):
    falso = instalar(monkeypatch, "listar_perfis", [])
    tipo = list(TipoPerfil)[0]
    status = list(StatusConta)[0]

    resposta = client.get(
        "/admin/perfis",
        params={"tipo": tipo.value, "status": status.value, "skip": 10, "limit": 20},
    )

    assert resposta.status_code == 200
    (_db, tipo_recebido, status_recebido, skip, limit), _ = falso.chamadas[0]
    assert tipo_recebido == tipo
    assert status_recebido == status
    assert skip == 10
    assert limit == 20


@pytest.mark.parametrize(
    "params",
    [
        {"skip": -1},
        {"limit": 0},
        {"limit": 101},
        {"tipo": "tipo-inexistente"},
        {"status": "status-inexistente"},
    ],
)
def test_listar_perfis_rejeita_parametros_invalidos(client, monkeypatch, params):
    falso = instalar(monkeypatch, "listar_perfis", [])

    resposta = client.get("/admin/perfis", params=params)

    assert resposta.status_code == 422
    assert falso.chamadas == []


# ------------------------------------------------------- GET /admin/perfis/{perfil_id}


def test_buscar_perfil_retorna_200(client, monkeypatch, perfil_payload):
    falso = instalar(monkeypatch, "buscar_perfil", perfil_payload)
    perfil_id = uuid4()

    resposta = client.get(f"/admin/perfis/{perfil_id}")

    assert resposta.status_code == 200
    assert resposta.json() == perfil_payload
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == perfil_id


def test_buscar_perfil_rejeita_uuid_invalido(client, monkeypatch):
    falso = instalar(monkeypatch, "buscar_perfil", None)

    resposta = client.get("/admin/perfis/nao-e-uuid")

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_buscar_perfil_propaga_erro_do_service(client, monkeypatch):
    from fastapi import HTTPException

    instalar(monkeypatch, "buscar_perfil", erro=HTTPException(404, "Perfil não encontrado"))

    resposta = client.get(f"/admin/perfis/{uuid4()}")

    assert resposta.status_code == 404
    assert resposta.json()["detail"] == "Perfil não encontrado"


# ------------------------------------------------------------- POST /admin/admins


@pytest.fixture
def admin_payload():
    """Corpo válido para AdminCreate. Ajuste os campos ao seu schema."""
    return {
        "nome": "Novo Admin",
        "email": "novo.admin@exemplo.com",
        "senha": "senha-sintetica-123",
    }


def test_criar_admin_retorna_201(client, monkeypatch, perfil_payload, admin_payload):
    falso = instalar(monkeypatch, "criar_admin", perfil_payload)
    chave = uuid4()

    resposta = client.post(
        "/admin/admins",
        json=admin_payload,
        headers={"Idempotency-Key": str(chave)},
    )

    assert resposta.status_code == 201
    assert resposta.json() == perfil_payload
    (_db, dados, chave_recebida), _ = falso.chamadas[0]
    assert chave_recebida == chave
    assert dados.email == admin_payload["email"]


def test_criar_admin_exige_header_de_idempotencia(client, monkeypatch, admin_payload):
    falso = instalar(monkeypatch, "criar_admin", None)

    resposta = client.post("/admin/admins", json=admin_payload)

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_criar_admin_rejeita_idempotency_key_que_nao_e_uuid(client, monkeypatch, admin_payload):
    falso = instalar(monkeypatch, "criar_admin", None)

    resposta = client.post(
        "/admin/admins",
        json=admin_payload,
        headers={"Idempotency-Key": "abc"},
    )

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_criar_admin_rejeita_corpo_invalido(client, monkeypatch):
    falso = instalar(monkeypatch, "criar_admin", None)

    resposta = client.post(
        "/admin/admins",
        json={},
        headers={"Idempotency-Key": str(uuid4())},
    )

    assert resposta.status_code == 422
    assert falso.chamadas == []


# ------------------------------------------------------- PATCH /admin/perfis/{id}


def test_atualizar_perfil_retorna_200(client, monkeypatch, perfil_payload):
    falso = instalar(monkeypatch, "atualizar_perfil", perfil_payload)
    perfil_id = uuid4()

    resposta = client.patch(f"/admin/perfis/{perfil_id}", json={"nome": "Nome Atualizado"})

    assert resposta.status_code == 200
    assert resposta.json() == perfil_payload
    (_db, id_recebido, dados), _ = falso.chamadas[0]
    assert id_recebido == perfil_id
    assert dados.nome == "Nome Atualizado"


def test_atualizar_perfil_rejeita_uuid_invalido(client, monkeypatch):
    falso = instalar(monkeypatch, "atualizar_perfil", None)

    resposta = client.patch("/admin/perfis/xyz", json={"nome": "Nome"})

    assert resposta.status_code == 422
    assert falso.chamadas == []


# ------------------------------------------------- PATCH /admin/perfis/{id}/status


def test_alterar_status_retorna_200_e_repassa_status(client, monkeypatch, perfil_payload):
    falso = instalar(monkeypatch, "alterar_status", perfil_payload)
    perfil_id = uuid4()
    novo_status = list(StatusConta)[0]

    resposta = client.patch(
        f"/admin/perfis/{perfil_id}/status",
        json={"status": novo_status.value},
    )

    assert resposta.status_code == 200
    assert resposta.json() == perfil_payload
    (_db, id_recebido, status_recebido), _ = falso.chamadas[0]
    assert id_recebido == perfil_id
    assert status_recebido == novo_status


def test_alterar_status_rejeita_status_invalido(client, monkeypatch):
    falso = instalar(monkeypatch, "alterar_status", None)

    resposta = client.patch(
        f"/admin/perfis/{uuid4()}/status",
        json={"status": "status-inexistente"},
    )

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_alterar_status_rejeita_corpo_vazio(client, monkeypatch):
    falso = instalar(monkeypatch, "alterar_status", None)

    resposta = client.patch(f"/admin/perfis/{uuid4()}/status", json={})

    assert resposta.status_code == 422
    assert falso.chamadas == []


# ------------------------------------------------------ DELETE /admin/perfis/{id}


def test_remover_perfil_retorna_204_sem_corpo(client, monkeypatch):
    falso = instalar(monkeypatch, "remover_perfil")
    perfil_id = uuid4()

    resposta = client.delete(f"/admin/perfis/{perfil_id}")

    assert resposta.status_code == 204
    assert resposta.content == b""
    (_db, id_recebido), _ = falso.chamadas[0]
    assert id_recebido == perfil_id


def test_remover_perfil_rejeita_uuid_invalido(client, monkeypatch):
    falso = instalar(monkeypatch, "remover_perfil")

    resposta = client.delete("/admin/perfis/xyz")

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_remover_perfil_propaga_erro_do_service(client, monkeypatch):
    from fastapi import HTTPException

    instalar(monkeypatch, "remover_perfil", erro=HTTPException(404, "Perfil não encontrado"))

    resposta = client.delete(f"/admin/perfis/{uuid4()}")

    assert resposta.status_code == 404

@pytest.mark.parametrize(
    "campo, valor",
    [
        ("cpf_cnpj", "11111111111"),
        ("email", "nao-e-email"),
        ("senha", "123"),
        ("senha", "x" * 31),
        ("nome", "A"),
        ("telefone", "123"),
    ],
)
def test_criar_admin_rejeita_campo_invalido(client, monkeypatch, admin_payload, campo, valor):
    falso = instalar(monkeypatch, "criar_admin", None)
    admin_payload[campo] = valor

    resposta = client.post(
        "/admin/admins", json=admin_payload, headers={"Idempotency-Key": str(uuid4())}
    )

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_criar_admin_normaliza_cpf(client, monkeypatch, perfil_payload, admin_payload):
    falso = instalar(monkeypatch, "criar_admin", perfil_payload)

    client.post("/admin/admins", json=admin_payload, headers={"Idempotency-Key": str(uuid4())})

    (_db, dados, _chave), _ = falso.chamadas[0]
    assert dados.cpf_cnpj == "52998224725"


@pytest.mark.parametrize("campo", ["nome", "email", "telefone", "data_nascimento"])
def test_atualizar_perfil_rejeita_campo_nulo(client, monkeypatch, campo):
    falso = instalar(monkeypatch, "atualizar_perfil", None)

    resposta = client.patch(f"/admin/perfis/{uuid4()}", json={campo: None})

    assert resposta.status_code == 422
    assert falso.chamadas == []


def test_atualizar_perfil_so_marca_campos_enviados(client, monkeypatch, perfil_payload):
    falso = instalar(monkeypatch, "atualizar_perfil", perfil_payload)

    client.patch(f"/admin/perfis/{uuid4()}", json={"telefone": "81988887777"})

    (_db, _id, dados), _ = falso.chamadas[0]
    assert dados.model_dump(exclude_unset=True) == {"telefone": "81988887777"}