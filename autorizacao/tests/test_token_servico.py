"""Validação de tokens M2M com assinatura RS256 real e JWKS substituído."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWKClient

import src.main as principal
from tests.conftest import ISSUER

AUDIENCIA = "https://perfis.test"
CLIENTE = "financeiro-worker"
CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OUTRA_CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def emitir(
    *,
    chave=CHAVE,
    cabecalho=None,
    remover=(),
    **claims,
):
    agora = datetime.now(timezone.utc)
    corpo = {
        "iss": ISSUER,
        "sub": f"servico:{CLIENTE}",
        "aud": AUDIENCIA,
        "iat": agora,
        "exp": agora + timedelta(minutes=5),
        "jti": str(uuid4()),
        "client_id": CLIENTE,
        "scope": "perfis:ler contas:ler",
        **claims,
    }
    for claim in remover:
        corpo.pop(claim)
    return jwt.encode(
        corpo,
        chave,
        algorithm="RS256",
        headers={"typ": "at+jwt", "kid": "chave-1", **(cabecalho or {})},
    )


class JwksFalso:
    def __init__(self, erro=None):
        self.erro = erro
        self.urls = []

    def get_signing_key_from_jwt(self, _token):
        if self.erro:
            raise self.erro
        return SimpleNamespace(key=CHAVE.public_key())


@pytest.fixture
def jwks(monkeypatch, configuracao):
    falso = JwksFalso()

    def cliente_jwks(url):
        falso.urls.append(url)
        return falso

    monkeypatch.setattr(principal, "_cliente_jwks", cliente_jwks)
    return falso


@pytest.fixture
def escopos_permitidos(banco):
    banco.escopos = {
        (CLIENTE, AUDIENCIA, "perfis:ler"),
        (CLIENTE, AUDIENCIA, "contas:ler"),
    }
    return banco.escopos


def validar(cliente, token, escopos=("perfis:ler",), audiencia=AUDIENCIA):
    return cliente.post(
        "/v1/tokens/servico/validar",
        headers={"Authorization": f"Bearer {token}"},
        json={"audiencia": audiencia, "escopos": list(escopos)},
    )


# ---------------------------------------------------------------------------
# Decodificação do JWT
# ---------------------------------------------------------------------------


def test_token_valido_devolve_client_id_e_escopos(jwks):
    claims = principal._decodificar_token_servico(emitir(), AUDIENCIA)

    assert claims == {"client_id": CLIENTE, "escopos": ["perfis:ler", "contas:ler"]}
    assert jwks.urls == ["http://auth-teste/.well-known/jwks.json"]


@pytest.mark.parametrize(
    "cabecalho",
    [{"typ": "JWT"}, {"typ": None}],
)
def test_tipo_de_token_diferente_de_at_jwt_e_recusado(jwks, cabecalho):
    assert principal._decodificar_token_servico(emitir(cabecalho=cabecalho), AUDIENCIA) is None
    assert jwks.urls == []


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "servico:outro-worker"},
        {"sub": "conta-de-usuario"},
        {"client_id": 42},
        {"scope": ["perfis:ler"]},
        {"scope": ""},
        {"scope": "perfis:lér"},
        {"role": "ADMIN"},
        {"sid": "sessao-de-usuario"},
    ],
    ids=[
        "sub-de-outro-cliente",
        "sub-de-usuario",
        "client-id-nao-texto",
        "scope-lista",
        "scope-vazio",
        "scope-nao-ascii",
        "claim-role",
        "claim-sid",
    ],
)
def test_claims_fora_do_contrato_m2m_sao_recusadas(jwks, claims):
    assert principal._decodificar_token_servico(emitir(**claims), AUDIENCIA) is None


@pytest.mark.parametrize("claim", ["jti", "client_id", "scope", "exp"])
def test_claim_obrigatoria_ausente_levanta_erro(jwks, claim):
    with pytest.raises(jwt.MissingRequiredClaimError):
        principal._decodificar_token_servico(emitir(remover=[claim]), AUDIENCIA)


def test_cliente_jwks_e_reaproveitado_por_url():
    principal._cliente_jwks.cache_clear()
    try:
        primeiro = principal._cliente_jwks("http://auth-teste/.well-known/jwks.json")
        segundo = principal._cliente_jwks("http://auth-teste/.well-known/jwks.json")
    finally:
        principal._cliente_jwks.cache_clear()

    assert isinstance(primeiro, PyJWKClient)
    assert primeiro is segundo


# ---------------------------------------------------------------------------
# Rota /v1/tokens/servico/validar
# ---------------------------------------------------------------------------


def test_rota_aceita_token_assinado_com_escopo_permitido(cliente, jwks, escopos_permitidos):
    resposta = validar(cliente, emitir(), escopos=["contas:ler", "perfis:ler"])

    assert resposta.status_code == 200
    assert resposta.json() == {
        "ativo": True,
        "client_id": CLIENTE,
        "audiencia": AUDIENCIA,
        "escopos": ["contas:ler", "perfis:ler"],
    }


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(lambda: emitir(chave=OUTRA_CHAVE), id="assinatura-de-outra-chave"),
        pytest.param(lambda: emitir(iss="http://emissor-falso"), id="issuer-errado"),
        pytest.param(lambda: emitir(aud="https://outro.test"), id="audiencia-errada"),
        pytest.param(
            lambda: emitir(exp=datetime.now(timezone.utc) - timedelta(seconds=1)),
            id="expirado",
        ),
        pytest.param(lambda: emitir(role="ADMIN"), id="token-de-usuario"),
        pytest.param(lambda: "nao.e.jwt", id="malformado"),
    ],
)
def test_rota_recusa_token_invalido_com_401(cliente, jwks, escopos_permitidos, token):
    resposta = validar(cliente, token())

    assert resposta.status_code == 401
    assert resposta.json() == {"erro": True, "mensagem": "Token de serviço inválido ou expirado"}


@pytest.mark.parametrize("authorization", [None, "Basic abc", "Bearer", "Bearer    "])
def test_rota_exige_bearer(cliente, jwks, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}

    resposta = cliente.post(
        "/v1/tokens/servico/validar",
        headers=headers,
        json={"audiencia": AUDIENCIA, "escopos": ["perfis:ler"]},
    )

    assert resposta.status_code == 401
    assert jwks.urls == []


def test_rota_recusa_escopo_repetido(cliente, jwks):
    resposta = validar(cliente, emitir(), escopos=["perfis:ler", "perfis:ler"])

    assert resposta.status_code == 400
    assert resposta.json() == {"erro": True, "mensagem": "Escopo repetido"}


@pytest.mark.parametrize("escopo", ["perfis ler", "perfis:lér", ""])
def test_rota_recusa_escopo_mal_formado(cliente, jwks, escopo):
    resposta = validar(cliente, emitir(), escopos=[escopo])

    assert resposta.status_code == 400
    assert resposta.json() == {"erro": True, "mensagem": "Formato de escopo inválido"}


@pytest.mark.parametrize(
    "corpo",
    [{"audiencia": "", "escopos": ["a"]}, {"audiencia": AUDIENCIA, "escopos": []}],
)
def test_rota_valida_corpo(cliente, jwks, corpo):
    resposta = cliente.post(
        "/v1/tokens/servico/validar",
        headers={"Authorization": "Bearer x"},
        json=corpo,
    )

    assert resposta.status_code == 422


def test_rota_recusa_escopo_removido_da_politica(cliente, jwks, banco):
    banco.escopos = {(CLIENTE, AUDIENCIA, "contas:ler")}

    resposta = validar(cliente, emitir(), escopos=["perfis:ler"])

    assert resposta.status_code == 403
    assert resposta.json() == {"erro": True, "mensagem": "Escopo não autorizado"}


def test_rota_nao_mistura_escopos_de_outra_audiencia(cliente, jwks, banco):
    banco.escopos = {(CLIENTE, "https://outro.test", "perfis:ler")}

    resposta = validar(cliente, emitir(), escopos=["perfis:ler"])

    assert resposta.status_code == 403


@pytest.mark.parametrize(
    "erro",
    [
        principal.PyJWKClientConnectionError("jwks offline"),
        OSError("rede"),
    ],
)
def test_rota_retorna_503_quando_jwks_indisponivel(cliente, jwks, erro):
    jwks.erro = erro

    resposta = validar(cliente, emitir())

    assert resposta.status_code == 503
    assert resposta.json() == {"erro": True, "mensagem": "Chaves públicas da Identidade indisponíveis"}


def test_rota_retorna_401_quando_kid_desconhecido(cliente, jwks):
    jwks.erro = principal.PyJWKClientError("kid não encontrado")

    resposta = validar(cliente, emitir())

    assert resposta.status_code == 401


def test_rota_retorna_503_quando_politica_indisponivel(cliente, jwks, banco):
    banco.falhas.add(principal.PermissaoClienteServico)

    resposta = validar(cliente, emitir())

    assert resposta.status_code == 503
    assert resposta.json() == {"erro": True, "mensagem": "Serviço de Autorização indisponível"}
