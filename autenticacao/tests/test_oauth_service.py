from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
import httpx
from fastapi import HTTPException
from pydantic import SecretStr

from src.modules.oauth import service
from src.modules.sessoes.models import CodigoAutorizacao, SessaoRefresh, SessaoSSO
from src.modules.clientes_servico import repository as repositorio_clientes_servico


class FakeDB:
    def __init__(self, registro=None):
        self.registro = registro
        self.resultados_scalar = []
        self.adicionados = []
        self.commits = 0

    def add(self, valor):
        self.adicionados.append(valor)

    def flush(self):
        pass

    def commit(self):
        self.commits += 1

    def scalar(self, _query):
        if self.resultados_scalar:
            return self.resultados_scalar.pop(0)
        return self.registro

    def query(self, _model):
        return self

    def filter(self, *_args):
        return self

    def update(self, *_args, **_kwargs):
        return 1


def test_login_rejeita_credencial_invalida(monkeypatch):
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_email", lambda *_, **__: None)
    with pytest.raises(HTTPException) as erro:
        service.login(FakeDB(), "a@b.com", "senha", "app", "api")
    assert erro.value.status_code == 401


def test_login_valido_consulta_status_e_emite_par(monkeypatch):
    conta_id = uuid4()
    cred = SimpleNamespace(conta_id=conta_id, senha_hash="hash", login_bloqueado_ate=None)
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_email", lambda *_, **__: cred)
    monkeypatch.setattr(service, "_hora_decisao", lambda _: datetime.now(timezone.utc))
    monkeypatch.setattr(service, "verificar_senha", lambda *_: True)
    monkeypatch.setattr(service, "obter_status_e_papel", lambda *_: ("ATIVO", "CLIENTE"))
    monkeypatch.setattr(service, "emitir_par", lambda *_: {"access_token": "a", "refresh_token": "r"})
    db = FakeDB()
    assert service.login(db, "a@b.com", "senha", "app", "api")["access_token"] == "a"
    assert db.commits == 1


def test_novo_refresh_persiste_somente_hash(monkeypatch):
    db = FakeDB()
    conta_id = uuid4()
    bruto, registro = service._novo_refresh(db, conta_id, "app", "api")
    assert registro.conta_id == conta_id
    assert registro.token_hash != bruto
    assert len(registro.token_hash) == 64


def test_refresh_desconhecido_retorna_401():
    with pytest.raises(HTTPException) as erro:
        service.renovar(FakeDB(), "desconhecido")
    assert erro.value.status_code == 401


def test_revogar_token_persiste_revogacao_da_familia():
    registro = SimpleNamespace(sessao_id=uuid4(), id=uuid4())
    db = FakeDB()
    db.resultados_scalar = [registro.sessao_id, None, registro.id]
    assert service.revogar(db, "refresh-valido") == {}
    assert db.commits == 1


def test_revogar_access_token_usa_sessao_e_persiste_familia(monkeypatch):
    sessao_id = uuid4()
    db = FakeDB()
    db.resultados_scalar = [None, None, uuid4()]
    monkeypatch.setattr(
        service,
        "_decodificar_access_token",
        lambda *_args, **_kwargs: {"sid": str(sessao_id)},
    )
    assert service.revogar(db, "access-token") == {}
    assert db.commits == 1


def test_revogar_token_desconhecido_e_idempotente(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(service, "_decodificar_access_token", lambda *_args, **_kwargs: None)
    assert service.revogar(db, "token-desconhecido") == {}
    assert db.commits == 0


def test_remover_credencial_revoga_sessoes_e_apaga_codigos(monkeypatch):
    conta_id = uuid4()
    removidas = []
    db = FakeDB()
    db.scalars = lambda _consulta: SimpleNamespace(all=lambda: [])
    db.execute = lambda _consulta: None
    monkeypatch.setattr(
        service.RepositorioCredenciais,
        "remover_por_conta_id",
        lambda _repositorio, conta: removidas.append(conta),
    )

    service.remover_credencial_e_revogar_sessoes(db, conta_id)

    assert removidas == [conta_id]
    assert db.commits == 1


def test_troca_codigo_valida_pkce_e_emite_tokens(monkeypatch):
    verifier = "a" * 43
    import base64, hashlib
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    registro = CodigoAutorizacao(
        id=uuid4(), codigo_hash=hashlib.sha256(b"codigo").hexdigest(),
        conta_id=uuid4(), client_id="app", redirect_uri="https://app.test/callback",
        code_challenge=challenge,
        expira_em=datetime.now(timezone.utc) + timedelta(minutes=1), usado_em=None,
    )
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        OAUTH_CLIENT_ID="app",
        OAUTH_REDIRECT_URI="https://app.test/callback",
        oauth_redirect_uris_permitidos={"https://app.test/callback"},
        JWT_AUDIENCE="api",
    ))
    monkeypatch.setattr(service, "obter_status_e_papel", lambda *_: ("ATIVO", "LOJA"))
    monkeypatch.setattr(service, "emitir_par", lambda *_: {"access_token": "ok"})
    db = FakeDB(registro)
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id",
                        lambda *_, **__: SimpleNamespace(login_bloqueado_ate=None))
    monkeypatch.setattr(service, "_hora_decisao", lambda _: datetime.now(timezone.utc))
    assert service.trocar_codigo(db, "codigo", verifier, "app", "https://app.test/callback")["access_token"] == "ok"
    assert registro.usado_em is not None


def test_introspeccao_retorna_inativo_para_jwt_invalido(monkeypatch):
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(JWT_ISSUER="issuer", JWT_AUDIENCE="api"))
    monkeypatch.setattr(
        service.jwt,
        "get_unverified_header",
        lambda *_: {"kid": "kid", "typ": "at+jwt", "alg": "RS256"},
    )
    monkeypatch.setattr(service, "carregar_chave_publica", lambda *_: object())
    monkeypatch.setattr(service.jwt, "decode", lambda *_args, **_kwargs: (_ for _ in ()).throw(jwt.InvalidTokenError()))
    assert service.introspeccionar(FakeDB(), "invalid") == {"active": False}


def test_introspeccao_ativa_devolve_papel_e_identificadores(monkeypatch):
    conta_id, sessao_id, jti = uuid4(), uuid4(), str(uuid4())
    monkeypatch.setattr(
        service,
        "_decodificar_access_token",
        lambda *_args, **_kwargs: {
            "sub": str(conta_id),
            "sid": str(sessao_id),
            "jti": jti,
            "role": "ENTREGADOR",
        },
    )
    db = FakeDB()
    db.resultados_scalar = [uuid4()]
    assert service.introspeccionar(db, "token") == {
        "active": True,
        "sub": str(conta_id),
        "jti": jti,
        "role": "ENTREGADOR",
    }


def test_decodificador_confere_tipo_assinatura_issuer_e_audience(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    claims = {
        "sub": str(conta_id),
        "sid": str(sessao_id),
        "jti": str(uuid4()),
        "role": "CLIENTE",
    }
    chamadas = {}
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(JWT_ISSUER="issuer", JWT_AUDIENCE="audiencia"),
    )
    monkeypatch.setattr(
        service.jwt,
        "get_unverified_header",
        lambda *_: {"typ": "at+jwt", "alg": "RS256", "kid": "chave-1"},
    )
    monkeypatch.setattr(service, "carregar_chave_publica", lambda kid: f"publica:{kid}")

    def decodificar(token, chave, **opcoes):
        chamadas.update(token=token, chave=chave, opcoes=opcoes)
        return claims

    monkeypatch.setattr(service.jwt, "decode", decodificar)
    assert service._decodificar_access_token("jwt") == claims
    assert chamadas["chave"] == "publica:chave-1"
    assert chamadas["opcoes"]["algorithms"] == ["RS256"]
    assert chamadas["opcoes"]["issuer"] == "issuer"
    assert chamadas["opcoes"]["audience"] == "audiencia"
    assert chamadas["opcoes"]["options"]["verify_exp"] is True


@pytest.mark.parametrize(
    "header",
    [
        {"typ": "JWT", "alg": "RS256", "kid": "chave-1"},
        {"typ": "at+jwt", "alg": "HS256", "kid": "chave-1"},
    ],
)
def test_decodificador_rejeita_tipo_ou_algoritmo_inesperado(monkeypatch, header):
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(JWT_ISSUER="issuer", JWT_AUDIENCE="audiencia"),
    )
    monkeypatch.setattr(service.jwt, "get_unverified_header", lambda *_: header)
    assert service._decodificar_access_token("jwt") is None


def test_decodificador_permita_validar_assinatura_de_token_expirado_no_logout(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    chamadas = []
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(JWT_ISSUER="issuer", JWT_AUDIENCE="audiencia"),
    )
    monkeypatch.setattr(
        service.jwt,
        "get_unverified_header",
        lambda *_: {"typ": "at+jwt", "alg": "RS256", "kid": "chave-1"},
    )
    monkeypatch.setattr(service, "carregar_chave_publica", lambda *_: "publica")
    monkeypatch.setattr(
        service.jwt,
        "decode",
        lambda *_args, **kwargs: (
            chamadas.append(kwargs),
            {
                "sub": str(conta_id),
                "sid": str(sessao_id),
                "jti": str(uuid4()),
                "role": "ADMIN",
            },
        )[1],
    )
    assert service._decodificar_access_token("jwt", permitir_expirado=True)["sid"] == str(sessao_id)
    assert chamadas[0]["options"]["verify_exp"] is False


def test_consulta_integrada_busca_status_e_papel(monkeypatch):
    conta_id = uuid4()
    chamadas = []
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        PERFIS_URL="http://perfis", PERFIS_STATUS_SERVICE_TOKEN=SecretStr("ps"),
        AUTORIZACAO_URL="http://rbac", AUTORIZACAO_SERVICE_TOKEN=SecretStr("r"),
        INTEGRATION_TIMEOUT_SECONDS=2,
    ))
    respostas = iter([
        {"conta_id": str(conta_id), "status": "ATIVO", "identidade_pronta": True},
        {"role": "ENTREGADOR"},
    ])
    monkeypatch.setattr(service, "_consultar_servico", lambda *args: (chamadas.append(args), next(respostas))[1])
    assert service.obter_status_e_papel(conta_id) == ("ATIVO", "ENTREGADOR")
    assert len(chamadas) == 2


def test_consulta_servico_retorna_json_e_trata_erros_de_integracao(monkeypatch):
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(INTEGRATION_TIMEOUT_SECONDS=1),
    )
    monkeypatch.setattr(
        service.httpx,
        "get",
        lambda *_args, **_kwargs: httpx.Response(
            200,
            json={"status": "ATIVO"},
            request=httpx.Request("GET", "http://perfis/status"),
        ),
    )
    assert service._consultar_servico("http://perfis/", "segredo", "/status") == {
        "status": "ATIVO"
    }


@pytest.mark.parametrize("status,codigo", [(404, 403), (500, 503)])
def test_consulta_servico_traduz_status_http(monkeypatch, status, codigo):
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(INTEGRATION_TIMEOUT_SECONDS=1),
    )
    resposta = httpx.Response(
        status,
        request=httpx.Request("GET", "http://perfis/status"),
    )
    monkeypatch.setattr(service.httpx, "get", lambda *_args, **_kwargs: resposta)
    with pytest.raises(HTTPException) as erro:
        service._consultar_servico("http://perfis", "segredo", "/status")
    assert erro.value.status_code == codigo


def test_consulta_servico_trata_timeout_como_503(monkeypatch):
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(INTEGRATION_TIMEOUT_SECONDS=1),
    )
    monkeypatch.setattr(
        service.httpx,
        "get",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(httpx.TimeoutException("timeout")),
    )
    with pytest.raises(HTTPException) as erro:
        service._consultar_servico("http://perfis", "segredo", "/status")
    assert erro.value.status_code == 503


@pytest.mark.parametrize(
    "perfil,codigo",
    [
        ({"status": "PENDENTE_APROVACAO", "identidade_pronta": True}, 403),
        ({"status": "SUSPENSO", "identidade_pronta": True}, 403),
        ({"status": "ATIVO", "identidade_pronta": False}, 403),
        ({"status": "ATIVO"}, 503),
        ({"status": "ATIVO", "identidade_pronta": "true"}, 503),
        ({"status": "desconhecido", "identidade_pronta": True}, 503),
        ({"status": "ATIVO", "identidade_pronta": True, "conta_id": "outra"}, 503),
    ],
)
def test_recusa_perfil_antes_de_consultar_rbac(monkeypatch, perfil, codigo):
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        PERFIS_URL="http://perfis", PERFIS_STATUS_SERVICE_TOKEN=SecretStr("ps"),
        AUTORIZACAO_URL="http://rbac", AUTORIZACAO_SERVICE_TOKEN=SecretStr("r"),
        INTEGRATION_TIMEOUT_SECONDS=2,
    ))
    conta_id = uuid4()
    respostas = iter([{"conta_id": str(conta_id), **perfil}])
    monkeypatch.setattr(service, "_consultar_servico", lambda *_: next(respostas))
    with pytest.raises(HTTPException) as erro:
        service.obter_status_e_papel(conta_id)
    assert erro.value.status_code == codigo


def test_emitir_par_cria_refresh_e_access(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    monkeypatch.setattr(
        service,
        "_novo_refresh",
        lambda *_args, **_kwargs: ("refresh", SimpleNamespace(sessao_id=sessao_id)),
    )
    monkeypatch.setattr(service, "emitir_access_token", lambda *args, **kwargs: (args, kwargs))
    resultado = service.emitir_par(FakeDB(), conta_id, "ADMIN", "app", "api")
    assert resultado["refresh_token"] == "refresh"
    assert resultado["access_token"][1]["sessao_id"] == sessao_id


def test_token_m2m_autentica_cliente_consulta_rbac_e_nao_emite_refresh(monkeypatch):
    cliente = SimpleNamespace(ativo=True, segredo_hash="hash")
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: cliente,
    )
    monkeypatch.setattr(service, "verificar_senha", lambda *_: True)
    monkeypatch.setattr(service, "obter_escopos_cliente_servico", lambda *_: {"pagamentos:ler"})
    tokens_emitidos = []
    monkeypatch.setattr(
        service,
        "emitir_access_token_servico",
        lambda *args: (tokens_emitidos.append(args), "jwt-m2m")[1],
    )
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(OAUTH_SERVICE_TOKEN_MINUTES=10),
    )

    db = FakeDB()
    resposta = service.emitir_token_cliente_servico(
        db,
        "financeiro-worker",
        "segredo",
        "https://financeiro.test",
        ["pagamentos:ler"],
    )

    assert resposta["access_token"] == "jwt-m2m"
    assert resposta["expires_in"] == 600
    assert resposta["scope"] == "pagamentos:ler"
    assert "refresh_token" not in resposta
    assert db.commits == 1
    assert tokens_emitidos == [
        ("financeiro-worker", "https://financeiro.test", ["pagamentos:ler"])
    ]


def test_token_m2m_rejeita_cliente_inativo_ou_segredo_invalido(monkeypatch):
    cliente = SimpleNamespace(ativo=True, segredo_hash="hash")
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: cliente,
    )
    monkeypatch.setattr(service, "verificar_senha", lambda *_: False)

    with pytest.raises(HTTPException) as erro:
        service.emitir_token_cliente_servico(
            FakeDB(), "worker", "segredo", "https://financeiro.test", ["pagamentos:ler"]
        )

    assert erro.value.status_code == 401


def test_token_m2m_rejeita_cliente_desativado(monkeypatch):
    cliente = SimpleNamespace(ativo=False, segredo_hash="hash")
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: cliente,
    )
    monkeypatch.setattr(service, "verificar_senha", lambda *_: True)

    with pytest.raises(HTTPException) as erro:
        service.emitir_token_cliente_servico(
            FakeDB(), "worker", "segredo", "https://financeiro.test", ["pagamentos:ler"]
        )

    assert erro.value.status_code == 401


def test_token_m2m_rejeita_escopo_nao_concedido(monkeypatch):
    cliente = SimpleNamespace(ativo=True, segredo_hash="hash")
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: cliente,
    )
    monkeypatch.setattr(service, "verificar_senha", lambda *_: True)
    monkeypatch.setattr(service, "obter_escopos_cliente_servico", lambda *_: {"pagamentos:ler"})

    with pytest.raises(HTTPException) as erro:
        service.emitir_token_cliente_servico(
            FakeDB(), "worker", "segredo", "https://financeiro.test", ["pagamentos:administrar"]
        )

    assert erro.value.status_code == 400


def test_auth_consulta_permissoes_do_rbac_com_credencial_interna(monkeypatch):
    chamadas = []
    config = SimpleNamespace(
        AUTORIZACAO_URL="http://rbac:8003",
        AUTORIZACAO_SERVICE_TOKEN=SecretStr("segredo-interno"),
        INTEGRATION_TIMEOUT_SECONDS=2,
    )
    monkeypatch.setattr(service, "Settings", lambda: config)
    monkeypatch.setattr(
        service,
        "_consultar_servico",
        lambda *args: (chamadas.append(args), {"escopos": ["pagamentos:ler"]})[1],
    )

    assert service.obter_escopos_cliente_servico("financeiro-worker", "https://financeiro.test") == {
        "pagamentos:ler"
    }
    assert chamadas[0][1] == "segredo-interno"
    assert "financeiro-worker" in chamadas[0][2]


def test_auth_rejeita_resposta_malformada_de_permissoes_do_rbac(monkeypatch):
    monkeypatch.setattr(
        service,
        "Settings",
        lambda: SimpleNamespace(
            AUTORIZACAO_URL="http://rbac:8003",
            AUTORIZACAO_SERVICE_TOKEN=SecretStr("segredo-interno"),
            INTEGRATION_TIMEOUT_SECONDS=2,
        ),
    )
    monkeypatch.setattr(service, "_consultar_servico", lambda *_: {"escopos": "pagamentos:ler"})

    with pytest.raises(HTTPException) as erro:
        service.obter_escopos_cliente_servico("worker", "https://financeiro.test")

    assert erro.value.status_code == 503


@pytest.mark.parametrize(
    "audiencia,escopos",
    [("", ["pagamentos:ler"]), ("https://financeiro.test", []), ("https://financeiro.test", ["pagamentos:ler"] * 2)],
)
def test_token_m2m_rejeita_recurso_ou_escopos_vazios_ou_repetidos(
    monkeypatch, audiencia, escopos
):
    cliente = SimpleNamespace(ativo=True, segredo_hash="hash")
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: cliente,
    )
    monkeypatch.setattr(service, "verificar_senha", lambda *_: True)

    with pytest.raises(HTTPException) as erro:
        service.emitir_token_cliente_servico(
            FakeDB(), "worker", "segredo", audiencia, escopos
        )

    assert erro.value.status_code == 400


def test_token_m2m_rejeita_cliente_inexistente(monkeypatch):
    monkeypatch.setattr(
        repositorio_clientes_servico.RepositorioClientesServico,
        "buscar_para_autenticacao",
        lambda *_: None,
    )
    with pytest.raises(HTTPException) as erro:
        service.emitir_token_cliente_servico(
            FakeDB(), "ausente", "segredo", "https://financeiro.test", ["pagamentos:ler"]
        )
    assert erro.value.status_code == 401


def test_renovar_rotaciona_refresh_e_preserva_familia(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    agora = datetime.now(timezone.utc)
    registro = SimpleNamespace(
        id=uuid4(), sessao_id=sessao_id, conta_id=conta_id, sso_sessao_id=None,
        revogado_em=None, expira_em=agora + timedelta(minutes=2),
        client_id="app", audiencia="api", substituido_por_id=None,
    )
    substituto = SimpleNamespace(id=uuid4())
    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id, None, uuid4(), registro]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())
    monkeypatch.setattr(service, "obter_status_e_papel", lambda *_: ("ATIVO", "CLIENTE"))
    monkeypatch.setattr(service, "_novo_refresh", lambda *_a, **_k: ("refresh-novo", substituto))
    monkeypatch.setattr(service, "emitir_access_token", lambda *_a, **_k: "access-novo")

    resposta = service.renovar(db, "refresh-antigo")

    assert resposta == {
        "access_token": "access-novo", "refresh_token": "refresh-novo",
        "token_type": "Bearer", "expires_in": 1500,
    }
    assert registro.revogado_em is not None
    assert registro.substituido_por_id == substituto.id
    assert db.commits == 1


@pytest.mark.parametrize(
    "registro,esperado",
    [
        (lambda agora: SimpleNamespace(revogado_em=agora, expira_em=agora + timedelta(minutes=1)), "revogada"),
        (lambda agora: SimpleNamespace(revogado_em=None, expira_em=agora - timedelta(seconds=1)), "expirado"),
    ],
)
def test_renovar_recusa_refresh_revogado_ou_expirado(monkeypatch, registro, esperado):
    conta_id, sessao_id = uuid4(), uuid4()
    agora = datetime.now(timezone.utc)
    token = registro(agora)
    token.id, token.sessao_id, token.conta_id = uuid4(), sessao_id, conta_id
    token.sso_sessao_id, token.client_id, token.audiencia = None, "app", "api"
    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id, None, uuid4(), token]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())

    with pytest.raises(HTTPException) as erro:
        service.renovar(db, "refresh-antigo")

    assert erro.value.status_code == 401
    assert esperado in erro.value.detail
    assert db.commits == (1 if esperado == "expirado" else 1)


def test_renovar_revoga_familia_quando_sso_ausente_ou_revogado(monkeypatch):
    conta_id, sessao_id, sso_id = uuid4(), uuid4(), uuid4()
    sso = SimpleNamespace(revogado_em=datetime.now(timezone.utc), expira_em=datetime.now(timezone.utc) + timedelta(hours=1))
    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id, sso_id, sso, uuid4()]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())

    with pytest.raises(HTTPException, match="Sessão SSO revogada ou expirada"):
        service.renovar(db, "refresh-antigo")

    assert db.commits == 1


def test_renovar_revoga_familia_quando_perfil_perde_elegibilidade(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    registro = SimpleNamespace(
        id=uuid4(), sessao_id=sessao_id, conta_id=conta_id, sso_sessao_id=None,
        revogado_em=None, expira_em=datetime.now(timezone.utc) + timedelta(minutes=1),
    )
    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id, None, uuid4(), registro]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())

    def conta_inativa(_conta):
        raise HTTPException(403, "Conta não está ativa")

    monkeypatch.setattr(service, "obter_status_e_papel", conta_inativa)
    with pytest.raises(HTTPException) as erro:
        service.renovar(db, "refresh-antigo")
    assert erro.value.status_code == 403
    assert db.commits == 1


def test_renovar_rejeita_credencial_ausente_ou_familia_sem_ancora(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: None)
    with pytest.raises(HTTPException, match="Refresh token inválido"):
        service.renovar(db, "refresh")

    db = FakeDB()
    db.resultados_scalar = [sessao_id, conta_id, None, None]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())
    with pytest.raises(HTTPException, match="Refresh token inválido"):
        service.renovar(db, "refresh")


def test_autorizar_sso_emite_codigo_novo_para_sessao_valida(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    agora = datetime.now(timezone.utc)
    sessao = SimpleNamespace(
        id=sessao_id, conta_id=conta_id, revogado_em=None,
        expira_em=agora + timedelta(hours=1), ultimo_uso_em=None,
    )
    db = FakeDB()
    db.resultados_scalar = [sessao, sessao]
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        OAUTH_CLIENT_ID="app", oauth_redirect_uris_permitidos={"https://app.test/callback"}
    ))
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())
    monkeypatch.setattr(service, "obter_status_e_papel", lambda *_: ("ATIVO", "CLIENTE"))

    codigo = service.autorizar_sso(
        db, "cookie-sso", "app", "https://app.test/callback", "a" * 43
    )

    assert codigo
    assert sessao.ultimo_uso_em is not None
    assert isinstance(db.adicionados[0], CodigoAutorizacao)
    assert db.adicionados[0].sso_sessao_id == sessao_id
    assert db.commits == 1


@pytest.mark.parametrize("token", ["", "x" * 513])
def test_autorizar_sso_ignora_token_vazio_ou_longo(monkeypatch, token):
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        OAUTH_CLIENT_ID="app", oauth_redirect_uris_permitidos={"https://app.test/callback"}
    ))
    assert service.autorizar_sso(
        FakeDB(), token, "app", "https://app.test/callback", "a" * 43
    ) is None


def test_autorizar_sso_recusa_sessao_desconhecida_credencial_ausente_ou_revogada(monkeypatch):
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        OAUTH_CLIENT_ID="app", oauth_redirect_uris_permitidos={"https://app.test/callback"}
    ))
    db = FakeDB()
    db.resultados_scalar = [None]
    assert service.autorizar_sso(db, "cookie", "app", "https://app.test/callback", "a" * 43) is None

    sessao = SimpleNamespace(id=uuid4(), conta_id=uuid4(), revogado_em=None)
    db = FakeDB()
    db.resultados_scalar = [sessao]
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: None)
    assert service.autorizar_sso(db, "cookie", "app", "https://app.test/callback", "a" * 43) is None

    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())
    db = FakeDB()
    db.resultados_scalar = [sessao, None]
    assert service.autorizar_sso(db, "cookie", "app", "https://app.test/callback", "a" * 43) is None


def test_autorizar_sso_expira_sessao_e_rejeita_configuracao_invalida(monkeypatch):
    conta_id, sessao_id = uuid4(), uuid4()
    sessao = SimpleNamespace(
        id=sessao_id, conta_id=conta_id, revogado_em=None,
        expira_em=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    monkeypatch.setattr(service, "Settings", lambda: SimpleNamespace(
        OAUTH_CLIENT_ID="app", oauth_redirect_uris_permitidos={"https://app.test/callback"}
    ))
    monkeypatch.setattr(service.RepositorioCredenciais, "buscar_por_conta_id", lambda *_a, **_k: object())
    db = FakeDB()
    db.resultados_scalar = [sessao, sessao]
    assert service.autorizar_sso(db, "cookie", "app", "https://app.test/callback", "a" * 43) is None
    assert sessao.revogado_em is not None
    assert db.commits == 1

    with pytest.raises(HTTPException, match="Cliente ou endereço de retorno inválido"):
        service.autorizar_sso(db, "cookie", "outro", "https://app.test/callback", "a" * 43)
