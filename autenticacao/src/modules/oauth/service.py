import hashlib
import base64
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from urllib.parse import quote

import httpx
import jwt
from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from src.core.config import Settings
from src.core.security import gerar_hash_senha, verificar_senha
from src.core.tokens import (
    carregar_chave_publica,
    emitir_access_token,
    emitir_access_token_servico,
)
from src.modules.credenciais.repository import RepositorioCredenciais
from src.modules.credenciais.models import Credencial
from src.modules.clientes_servico.repository import RepositorioClientesServico
from src.modules.sessoes.models import CodigoAutorizacao, SessaoRefresh, SessaoSSO

PAPEIS_VALIDOS = {"CLIENTE", "LOJA", "ENTREGADOR", "ADMIN"}
DIAS_REFRESH = 7
DIAS_SESSAO_SSO = 7
LIMITE_FALHAS_LOGIN = 5
JANELA_LOGIN = timedelta(minutes=15)
MENSAGEM_CREDENCIAIS_INVALIDAS = "Usuário ou senha inválidos"
_HASH_FICTICIO = gerar_hash_senha(secrets.token_urlsafe(32))


class EscopoClienteNaoAutorizado(HTTPException):
    def __init__(self) -> None:
        super().__init__(400, "Escopo ou audiência não autorizados")


def _consultar_servico(url: str, token: str, caminho: str) -> dict:
    try:
        resposta = httpx.get(
            f"{url.rstrip('/')}{caminho}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=Settings().INTEGRATION_TIMEOUT_SECONDS,
        )
        resposta.raise_for_status()
        dados = resposta.json()
        if not isinstance(dados, dict):
            raise ValueError("Resposta interna esperada como objeto")
        return dados
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            raise HTTPException(403, "Conta não elegível para autenticação") from None
        raise HTTPException(503, "Serviço de identidade indisponível") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Serviço de identidade indisponível") from None


def obter_status_e_papel(conta_id: UUID) -> tuple[str, str]:
    config = Settings()
    perfil = _consultar_servico(
        config.PERFIS_URL,
        config.PERFIS_STATUS_SERVICE_TOKEN.get_secret_value(),
        f"/v1/interno/contas/{conta_id}/status",
    )
    status = perfil.get("status")
    identidade_pronta = perfil.get("identidade_pronta")
    if (
        perfil.get("conta_id") != str(conta_id)
        or status not in ("ATIVO", "PENDENTE_APROVACAO", "SUSPENSO")
        or not isinstance(identidade_pronta, bool)
    ):
        raise HTTPException(503, "Resposta inválida do serviço de Perfis")
    if status != "ATIVO" or not identidade_pronta:
        raise HTTPException(403, "Conta não está ativa")

    papel = _consultar_servico(
        config.AUTORIZACAO_URL,
        config.AUTORIZACAO_SERVICE_TOKEN.get_secret_value(),
        f"/v1/interno/contas/{conta_id}/papel",
    )
    role = papel.get("role")
    if not isinstance(role, str) or role not in PAPEIS_VALIDOS:
        raise HTTPException(403, "Papel da conta inválido")
    return status, role


def obter_escopos_cliente_servico(client_id: str, audiencia: str) -> set[str]:
    config = Settings()
    caminho = (
        f"/v1/interno/clientes/{quote(client_id, safe='')}/permissoes"
        f"?audiencia={quote(audiencia, safe='')}"
    )
    resposta = _consultar_servico(
        config.AUTORIZACAO_URL,
        config.AUTORIZACAO_SERVICE_TOKEN.get_secret_value(),
        caminho,
    )
    escopos = resposta.get("escopos")
    if not isinstance(escopos, list) or any(not isinstance(item, str) for item in escopos):
        raise HTTPException(503, "Resposta inválida do serviço de Autorização")
    return set(escopos)


def emitir_token_cliente_servico(
    db: Session,
    client_id: str,
    segredo: str,
    audiencia: str,
    escopos_solicitados: list[str],
) -> dict:
    cliente = RepositorioClientesServico(db).buscar_para_autenticacao(client_id)
    if (
        cliente is None
        or not cliente.ativo
        or not verificar_senha(segredo, cliente.segredo_hash)
    ):
        raise HTTPException(401, "Cliente ou segredo inválido")
    if not audiencia or not escopos_solicitados:
        raise HTTPException(400, "Audiência e ao menos um escopo são obrigatórios")
    if len(set(escopos_solicitados)) != len(escopos_solicitados):
        raise HTTPException(400, "Escopo repetido")

    permitidos = obter_escopos_cliente_servico(client_id, audiencia)
    if not set(escopos_solicitados).issubset(permitidos):
        raise EscopoClienteNaoAutorizado()

    access_token = emitir_access_token_servico(
        client_id,
        audiencia,
        escopos_solicitados,
    )
    # A leitura da credencial é bloqueada até a decisão de emissão ser
    # concluída; comandos de rotação/desativação usam a mesma linha-âncora.
    db.commit()
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": Settings().OAUTH_SERVICE_TOKEN_MINUTES * 60,
        "scope": " ".join(sorted(set(escopos_solicitados))),
    }


def _novo_refresh(
    db: Session,
    conta_id: UUID,
    client_id: str,
    audience: str,
    sessao_id: UUID | None = None,
    sso_sessao_id: UUID | None = None,
):
    agora = datetime.now(timezone.utc)
    token = secrets.token_urlsafe(48)
    registro = SessaoRefresh(
        id=uuid4(),
        sessao_id=sessao_id or uuid4(),
        conta_id=conta_id,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        client_id=client_id,
        audiencia=audience,
        sso_sessao_id=sso_sessao_id,
        expira_em=agora + timedelta(days=DIAS_REFRESH),
    )
    db.add(registro)
    db.flush()
    return token, registro


def emitir_par(
    db: Session,
    conta_id: UUID,
    role: str,
    client_id: str,
    audience: str,
    sso_sessao_id: UUID | None = None,
):
    refresh, registro = _novo_refresh(
        db, conta_id, client_id, audience, sso_sessao_id=sso_sessao_id
    )
    access = emitir_access_token(conta_id, role, audience, client_id, sessao_id=registro.sessao_id)
    return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": 1500}


def _bloquear_familia(db: Session, sessao_id: UUID) -> bool:
    """Serializa refresh e logout na linha-âncora estável da família."""
    ancora = db.scalar(
        select(SessaoRefresh.id)
        .where(SessaoRefresh.sessao_id == sessao_id)
        .order_by(SessaoRefresh.criado_em, SessaoRefresh.id)
        .limit(1)
        .with_for_update()
    )
    return ancora is not None


def _hora_decisao(db: Session) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def _login_bloqueado(credencial: Credencial, agora: datetime) -> bool:
    prazo = credencial.login_bloqueado_ate
    return prazo is not None and agora < prazo


def _validar_credencial_para_login(db: Session, email: str, senha: str) -> Credencial:
    credencial = RepositorioCredenciais(db).buscar_por_email(email, bloquear=True)
    if credencial is None:
        verificar_senha(senha, _HASH_FICTICIO)
        raise HTTPException(401, MENSAGEM_CREDENCIAIS_INVALIDAS)

    agora = _hora_decisao(db)
    if _login_bloqueado(credencial, agora):
        verificar_senha(senha, _HASH_FICTICIO)
        raise HTTPException(401, MENSAGEM_CREDENCIAIS_INVALIDAS)
    if verificar_senha(senha, credencial.senha_hash):
        return credencial

    falhas_recentes = [falha for falha in credencial.falhas_login if falha > agora - JANELA_LOGIN]
    falhas_recentes.append(agora)
    credencial.falhas_login = falhas_recentes
    credencial.login_bloqueado_ate = (
        agora + JANELA_LOGIN if len(falhas_recentes) >= LIMITE_FALHAS_LOGIN else None
    )
    db.commit()
    raise HTTPException(401, MENSAGEM_CREDENCIAIS_INVALIDAS)


def login(db: Session, email: str, senha: str, client_id: str, audience: str):
    credencial = _validar_credencial_para_login(db, email, senha)
    _, role = obter_status_e_papel(credencial.conta_id)
    resposta = emitir_par(db, credencial.conta_id, role, client_id, audience)
    credencial.falhas_login = []
    credencial.login_bloqueado_ate = None
    db.commit()
    return resposta


def renovar(db: Session, token: str):
    digest = hashlib.sha256(token.encode()).hexdigest()
    sessao_id = db.scalar(
        select(SessaoRefresh.sessao_id).where(SessaoRefresh.token_hash == digest)
    )
    if sessao_id is None:
        raise HTTPException(401, "Refresh token inválido")
    conta_id = db.scalar(
        select(SessaoRefresh.conta_id).where(SessaoRefresh.token_hash == digest)
    )
    if conta_id is None or RepositorioCredenciais(db).buscar_por_conta_id(
        conta_id, bloquear=True
    ) is None:
        raise HTTPException(401, "Refresh token inválido")
    sso_sessao_id = db.scalar(
        select(SessaoRefresh.sso_sessao_id).where(SessaoRefresh.token_hash == digest)
    )
    agora = datetime.now(timezone.utc)
    sessao_sso = None
    if sso_sessao_id is not None:
        sessao_sso = db.scalar(
            select(SessaoSSO)
            .where(SessaoSSO.id == sso_sessao_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            sessao_sso is None
            or sessao_sso.revogado_em is not None
            or sessao_sso.expira_em <= agora
        ):
            if _bloquear_familia(db, sessao_id):
                db.query(SessaoRefresh).filter(
                    SessaoRefresh.sessao_id == sessao_id,
                    SessaoRefresh.revogado_em.is_(None),
                ).update({SessaoRefresh.revogado_em: agora}, synchronize_session=False)
                db.commit()
            raise HTTPException(401, "Sessão SSO revogada ou expirada")
    if not _bloquear_familia(db, sessao_id):
        raise HTTPException(401, "Refresh token inválido")
    registro = db.scalar(
        select(SessaoRefresh)
        .where(SessaoRefresh.token_hash == digest)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if registro is None:
        raise HTTPException(401, "Refresh token inválido")
    if registro.revogado_em is not None:
        db.query(SessaoRefresh).filter(SessaoRefresh.sessao_id == registro.sessao_id).update(
            {SessaoRefresh.revogado_em: agora}, synchronize_session=False
        )
        db.commit()
        raise HTTPException(401, "Sessão revogada")
    if registro.expira_em <= agora:
        registro.revogado_em = agora
        db.commit()
        raise HTTPException(401, "Refresh token expirado")
    try:
        _, role = obter_status_e_papel(registro.conta_id)
    except HTTPException as exc:
        if exc.status_code == 403:
            db.query(SessaoRefresh).filter(SessaoRefresh.sessao_id == registro.sessao_id).update(
                {SessaoRefresh.revogado_em: agora}, synchronize_session=False
            )
            db.commit()
        raise
    registro.revogado_em = agora
    refresh, substituto = _novo_refresh(
        db,
        registro.conta_id,
        registro.client_id,
        registro.audiencia,
        registro.sessao_id,
        registro.sso_sessao_id,
    )
    registro.substituido_por_id = substituto.id
    access = emitir_access_token(
        registro.conta_id, role, registro.audiencia, registro.client_id,
        sessao_id=registro.sessao_id,
    )
    db.commit()
    return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": 1500}


def remover_credencial_e_revogar_sessoes(db: Session, conta_id: UUID) -> None:
    """Remove a conta no Auth e revoga todos os tokens numa transação.

    A mesma ordem de locks é usada pelo fluxo de refresh: primeiro a credencial,
    depois as linhas de sessão. Códigos de autorização são bloqueados antes da
    credencial, como na troca PKCE, para evitar emissão concorrente durante a
    exclusão da conta.
    """
    db.scalars(
        select(CodigoAutorizacao.id)
        .where(CodigoAutorizacao.conta_id == conta_id)
        .with_for_update()
    ).all()
    RepositorioCredenciais(db).remover_por_conta_id(conta_id)
    agora = datetime.now(timezone.utc)
    db.execute(
        update(SessaoRefresh)
        .where(
            SessaoRefresh.conta_id == conta_id,
            SessaoRefresh.revogado_em.is_(None),
        )
        .values(revogado_em=agora)
    )
    db.execute(
        update(SessaoSSO)
        .where(SessaoSSO.conta_id == conta_id, SessaoSSO.revogado_em.is_(None))
        .values(revogado_em=agora)
    )
    db.execute(delete(CodigoAutorizacao).where(CodigoAutorizacao.conta_id == conta_id))
    db.commit()


def revogar(db: Session, token: str) -> dict:
    """Revoga toda a família usando refresh token ou access token assinado.

    A resposta é sempre vazia para não revelar se o token era conhecido. Para um
    access token expirado, a assinatura e os demais claims continuam sendo
    verificados; isso permite logout mesmo quando a tela ficou aberta por mais
    tempo que a validade do access token.
    """
    digest = hashlib.sha256(token.encode()).hexdigest()
    sessao_id = db.scalar(
        select(SessaoRefresh.sessao_id).where(SessaoRefresh.token_hash == digest)
    )
    if sessao_id is None:
        claims = _decodificar_access_token(token, permitir_expirado=True)
        if claims is None:
            return {}
        sessao_id = UUID(claims["sid"])
    sso_sessao_id = db.scalar(
        select(SessaoRefresh.sso_sessao_id)
        .where(SessaoRefresh.sessao_id == sessao_id)
        .limit(1)
    )
    sessao_sso = None
    if sso_sessao_id is not None:
        sessao_sso = db.scalar(
            select(SessaoSSO)
            .where(SessaoSSO.id == sso_sessao_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    # Para SSO, logout e refresh bloqueiam primeiro a sessão SSO e depois a
    # âncora da família. Sem SSO, continuam serializados pela âncora da família.
    if not _bloquear_familia(db, sessao_id):
        return {}

    agora = datetime.now(timezone.utc)
    if sso_sessao_id is not None:
        if sessao_sso is not None and sessao_sso.revogado_em is None:
            sessao_sso.revogado_em = agora
        db.query(SessaoRefresh).filter(
            SessaoRefresh.sso_sessao_id == sso_sessao_id,
            SessaoRefresh.revogado_em.is_(None),
        ).update({SessaoRefresh.revogado_em: agora}, synchronize_session=False)
    else:
        db.query(SessaoRefresh).filter(
            SessaoRefresh.sessao_id == sessao_id,
            SessaoRefresh.revogado_em.is_(None),
        ).update({SessaoRefresh.revogado_em: agora}, synchronize_session=False)
    db.commit()
    return {}


def _decodificar_access_token(token: str, *, permitir_expirado: bool = False) -> dict | None:
    """Valida claims e assinatura; não registra nem retorna dados fora do processo."""
    config = Settings()
    try:
        header = jwt.get_unverified_header(token)
        if header.get("typ") != "at+jwt" or header.get("alg") != "RS256":
            return None
        claims = jwt.decode(
            token,
            carregar_chave_publica(header.get("kid", "")),
            algorithms=["RS256"],
            issuer=config.JWT_ISSUER,
            audience=config.JWT_AUDIENCE,
            options={
                "require": ["exp", "iat", "sub", "jti", "sid", "role"],
                "verify_exp": not permitir_expirado,
            },
        )
        UUID(claims["sub"])
        UUID(claims["sid"])
        if claims["role"] not in PAPEIS_VALIDOS:
            return None
        return claims
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError, OSError):
        return None


def introspeccionar(db: Session, token: str) -> dict:
    claims = _decodificar_access_token(token)
    if claims is None:
        return {"active": False}
    sessao_id = UUID(claims["sid"])
    ativa = db.scalar(
        select(SessaoRefresh.id).where(
            SessaoRefresh.sessao_id == sessao_id,
            SessaoRefresh.revogado_em.is_(None),
            SessaoRefresh.expira_em > datetime.now(timezone.utc),
        ).limit(1)
    ) is not None
    if not ativa:
        return {"active": False}
    return {
        "active": True,
        "sub": claims["sub"],
        "jti": claims["jti"],
        "role": claims["role"],
    }


def _criar_codigo_autorizacao(
    db: Session,
    conta_id: UUID,
    client_id: str,
    redirect_uri: str,
    challenge: str,
    sso_sessao_id: UUID | None,
) -> str:
    codigo = secrets.token_urlsafe(32)
    db.add(
        CodigoAutorizacao(
            id=uuid4(),
            codigo_hash=hashlib.sha256(codigo.encode()).hexdigest(),
            conta_id=conta_id,
            client_id=client_id,
            redirect_uri=redirect_uri,
            code_challenge=challenge,
            sso_sessao_id=sso_sessao_id,
            expira_em=datetime.now(timezone.utc) + timedelta(minutes=3),
        )
    )
    return codigo


def autorizar(
    db: Session,
    email: str,
    senha: str,
    client_id: str,
    redirect_uri: str,
    challenge: str,
    token_sso: str | None = None,
):
    config = Settings()
    if client_id != config.OAUTH_CLIENT_ID or redirect_uri not in config.oauth_redirect_uris_permitidos:
        raise HTTPException(400, "Cliente ou endereço de retorno inválido")
    credencial = _validar_credencial_para_login(db, email, senha)
    _, _role = obter_status_e_papel(credencial.conta_id)
    sso_sessao_id = uuid4() if token_sso else None
    if token_sso:
        db.add(
            SessaoSSO(
                id=sso_sessao_id,
                conta_id=credencial.conta_id,
                token_hash=hashlib.sha256(token_sso.encode()).hexdigest(),
                expira_em=datetime.now(timezone.utc) + timedelta(days=DIAS_SESSAO_SSO),
            )
        )
        db.flush()
    codigo = _criar_codigo_autorizacao(
        db, credencial.conta_id, client_id, redirect_uri, challenge, sso_sessao_id
    )
    credencial.falhas_login = []
    credencial.login_bloqueado_ate = None
    db.commit()
    return codigo


def autorizar_sso(
    db: Session,
    token_sso: str,
    client_id: str,
    redirect_uri: str,
    challenge: str,
) -> str | None:
    """Reutiliza uma sessão de navegador válida e gera um código PKCE novo."""
    config = Settings()
    if client_id != config.OAUTH_CLIENT_ID or redirect_uri not in config.oauth_redirect_uris_permitidos:
        raise HTTPException(400, "Cliente ou endereço de retorno inválido")
    if not token_sso or len(token_sso) > 512:
        return None
    digest = hashlib.sha256(token_sso.encode()).hexdigest()
    sessao_identificada = db.scalar(
        select(SessaoSSO).where(SessaoSSO.token_hash == digest)
    )
    if sessao_identificada is None:
        return None
    credencial = RepositorioCredenciais(db).buscar_por_conta_id(
        sessao_identificada.conta_id, bloquear=True
    )
    if credencial is None:
        return None
    sessao = db.scalar(
        select(SessaoSSO)
        .where(
            SessaoSSO.id == sessao_identificada.id,
            SessaoSSO.token_hash == digest,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if sessao is None or sessao.revogado_em is not None:
        return None
    agora = datetime.now(timezone.utc)
    if sessao.expira_em <= agora:
        sessao.revogado_em = agora
        db.commit()
        return None
    obter_status_e_papel(sessao.conta_id)
    codigo = _criar_codigo_autorizacao(
        db, sessao.conta_id, client_id, redirect_uri, challenge, sessao.id
    )
    sessao.ultimo_uso_em = agora
    db.commit()
    return codigo


def trocar_codigo(db: Session, codigo: str, verifier: str, client_id: str, redirect_uri: str):
    if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
        raise HTTPException(400, "Verificador PKCE inválido")
    config = Settings()
    if client_id != config.OAUTH_CLIENT_ID or redirect_uri not in config.oauth_redirect_uris_permitidos:
        raise HTTPException(400, "Cliente ou endereço de retorno inválido")
    registro = db.scalar(
        select(CodigoAutorizacao)
        .where(CodigoAutorizacao.codigo_hash == hashlib.sha256(codigo.encode()).hexdigest())
        .with_for_update()
    )
    if registro is None or registro.usado_em is not None:
        raise HTTPException(400, "Código de autorização inválido ou expirado")
    desafio = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    if not secrets.compare_digest(desafio, registro.code_challenge):
        raise HTTPException(400, "Verificador PKCE inválido")
    credencial = RepositorioCredenciais(db).buscar_por_conta_id(registro.conta_id, bloquear=True)
    agora = _hora_decisao(db)
    if registro.expira_em <= agora:
        raise HTTPException(400, "Código de autorização inválido ou expirado")
    if registro.sso_sessao_id is not None:
        sessao_sso = db.scalar(
            select(SessaoSSO)
            .where(SessaoSSO.id == registro.sso_sessao_id)
            .with_for_update()
        )
        if (
            sessao_sso is None
            or sessao_sso.revogado_em is not None
            or sessao_sso.expira_em <= agora
        ):
            raise HTTPException(400, "Código de autorização inválido ou expirado")
    if credencial is None or _login_bloqueado(credencial, agora):
        raise HTTPException(401, MENSAGEM_CREDENCIAIS_INVALIDAS)
    _, role = obter_status_e_papel(registro.conta_id)
    registro.usado_em = agora
    resposta = emitir_par(
        db,
        registro.conta_id,
        role,
        client_id,
        config.JWT_AUDIENCE,
        registro.sso_sessao_id,
    )
    db.commit()
    return resposta
