from uuid import uuid4

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from src.core import permissoes
from src.core.exceptions import ServicoIndisponivel
from src.core.permissoes import (
    UsuarioAutenticado,
    exigir_permissao,
    protegida,
    usuario_autenticado,
)


class RespostaFalsa:
    def __init__(self, status_code=200, corpo=None, json_invalido=False):
        self.status_code = status_code
        self._corpo = corpo
        self._json_invalido = json_invalido

    def json(self):
        if self._json_invalido:
            raise ValueError("json inválido")
        return self._corpo


def credenciais(token="token-sintetico"):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


@pytest.fixture
def rbac(monkeypatch):
    """Substitui httpx.post e registra a chamada."""
    estado = {"resposta": None, "erro": None, "chamadas": []}

    def falso(url, **kwargs):
        estado["chamadas"].append((url, kwargs))
        if estado["erro"]:
            raise estado["erro"]
        return estado["resposta"]

    monkeypatch.setattr(permissoes.httpx, "post", falso)
    return estado


# ------------------------------------------------------- usuario_autenticado


def test_token_valido_devolve_usuario(rbac):
    conta_id = uuid4()
    rbac["resposta"] = RespostaFalsa(
        200, {"conta_id": str(conta_id), "role": "ADMIN", "permissoes": ["a:b", "c:d"]}
    )

    usuario = usuario_autenticado(credenciais("meu-token"))

    assert usuario == UsuarioAutenticado(conta_id, "ADMIN", frozenset({"a:b", "c:d"}))
    url, kwargs = rbac["chamadas"][0]
    assert url.endswith("/v1/tokens/validar")
    assert kwargs["headers"] == {"Authorization": "Bearer meu-token"}


@pytest.mark.parametrize("cred", [None, credenciais(""), credenciais("   ")])
def test_sem_token_ou_token_vazio_levanta_401_sem_chamar_rbac(rbac, cred):
    with pytest.raises(HTTPException) as erro:
        usuario_autenticado(cred)

    assert erro.value.status_code == 401
    assert rbac["chamadas"] == []


def test_rbac_respondendo_401_levanta_401(rbac):
    rbac["resposta"] = RespostaFalsa(401)

    with pytest.raises(HTTPException) as erro:
        usuario_autenticado(credenciais())

    assert erro.value.status_code == 401
    assert erro.value.headers == {"WWW-Authenticate": "Bearer"}


@pytest.mark.parametrize("status", [403, 404, 500, 502, 503])
def test_rbac_com_status_inesperado_falha_fechada(rbac, status):
    rbac["resposta"] = RespostaFalsa(status)

    with pytest.raises(ServicoIndisponivel):
        usuario_autenticado(credenciais())


@pytest.mark.parametrize("erro", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
def test_rbac_fora_do_ar_levanta_servico_indisponivel(rbac, erro):
    rbac["erro"] = erro

    with pytest.raises(ServicoIndisponivel):
        usuario_autenticado(credenciais())


@pytest.mark.parametrize(
    "corpo",
    [
        {},
        {"conta_id": str(uuid4()), "role": "ADMIN"},  # sem permissoes
        {"conta_id": str(uuid4()), "permissoes": []},  # sem role
        {"role": "ADMIN", "permissoes": []},  # sem conta_id
        {"conta_id": "nao-uuid", "role": "ADMIN", "permissoes": []},
        {"conta_id": str(uuid4()), "role": "ADMIN", "permissoes": "a:b"},
        {"conta_id": str(uuid4()), "role": "ADMIN", "permissoes": ["a:b", 1]},
        {"conta_id": str(uuid4()), "role": "ADMIN", "permissoes": None},
        ["lista", "no", "lugar", "de", "dict"],
    ],
)
def test_resposta_malformada_do_rbac_falha_fechada(rbac, corpo):
    rbac["resposta"] = RespostaFalsa(200, corpo)

    with pytest.raises(ServicoIndisponivel):
        usuario_autenticado(credenciais())


def test_corpo_que_nao_e_json_falha_fechada(rbac):
    rbac["resposta"] = RespostaFalsa(200, json_invalido=True)

    with pytest.raises(ServicoIndisponivel):
        usuario_autenticado(credenciais())


# ------------------------------------------------------- exigir_permissao


def test_exigir_permissao_sem_nenhuma_permissao_levanta_erro():
    with pytest.raises(ValueError):
        exigir_permissao()


def test_exigir_permissao_proprio_sem_dono_levanta_erro():
    with pytest.raises(ValueError):
        exigir_permissao(proprio="perfil:editar_proprio")


def test_protegida_devolve_dependencia_e_respostas_do_openapi():
    config = protegida(qualquer="a:b")

    assert len(config["dependencies"]) == 1
    assert set(config["responses"]) == {401, 403, 503}


# ---------------------------------------------- permissão "próprio" (dono)


@pytest.fixture
def app_proprio():
    app = FastAPI()

    @app.patch(
        "/itens/{item_id}",
        **protegida(qualquer="itens:editar_qualquer", proprio="itens:editar_proprio", dono="item_id"),
    )
    def editar(item_id: str):
        return {"ok": True}

    return app


def logar_como(app, *perms, conta_id):
    app.dependency_overrides[usuario_autenticado] = lambda: UsuarioAutenticado(
        conta_id=conta_id, role="USER", permissoes=frozenset(perms)
    )
    return TestClient(app)


def test_proprio_libera_quando_o_recurso_e_da_conta(app_proprio):
    conta = uuid4()
    client = logar_como(app_proprio, "itens:editar_proprio", conta_id=conta)

    assert client.patch(f"/itens/{conta}").status_code == 200


def test_proprio_bloqueia_recurso_de_outra_conta(app_proprio):
    client = logar_como(app_proprio, "itens:editar_proprio", conta_id=uuid4())

    assert client.patch(f"/itens/{uuid4()}").status_code == 403


def test_proprio_bloqueia_quando_id_da_rota_nao_e_uuid(app_proprio):
    client = logar_como(app_proprio, "itens:editar_proprio", conta_id=uuid4())

    assert client.patch("/itens/nao-e-uuid").status_code == 403


def test_qualquer_libera_recurso_de_outra_conta(app_proprio):
    client = logar_como(app_proprio, "itens:editar_qualquer", conta_id=uuid4())

    assert client.patch(f"/itens/{uuid4()}").status_code == 200


def test_ser_dono_sem_a_permissao_proprio_nao_basta(app_proprio):
    conta = uuid4()
    client = logar_como(app_proprio, "outra:permissao", conta_id=conta)

    assert client.patch(f"/itens/{conta}").status_code == 403