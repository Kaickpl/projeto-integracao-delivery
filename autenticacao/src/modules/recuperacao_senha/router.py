from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.responses import Response

from src.core.config import Settings
from src.core.database import get_db
from src.modules.recuperacao_senha import service

router = APIRouter(prefix="/v1/senha", tags=["Troca de senha"])


class PedidoTroca(BaseModel):
    email: EmailStr = Field(examples=["cliente@example.com"])

    @field_validator("email", mode="before")
    @classmethod
    def validar_comprimento_email(cls, email: object) -> object:
        if isinstance(email, str) and len(email) > 255:
            raise ValueError("E-mail deve ter até 255 caracteres")
        return email


class PedidoAceito(BaseModel):
    token: str
    expira_em_minutos: int


class NovaSenha(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    # Mesmas regras do cadastro em Perfis.
    senha: str = Field(min_length=6, max_length=30, examples=["nova-senha-ficticia"])


class ErroTroca(BaseModel):
    detail: str


@router.post(
    "/esqueci",
    response_model=PedidoAceito,
    summary="Começar a troca de senha pelo e-mail",
    description=(
        "Versão simplificada para o projeto da disciplina, sem envio de e-mail: se o "
        "e-mail tiver conta, devolve um token de uso único para POST /v1/senha/redefinir, "
        "válido por SENHA_RECUPERACAO_MINUTOS. Quem sabe o e-mail de uma conta consegue "
        "trocar a senha dela. Até 5 pedidos por conta a cada 15 minutos."
    ),
    responses={
        404: {"model": ErroTroca, "description": "Não há conta com este e-mail"},
        429: {"model": ErroTroca, "description": "Muitos pedidos para a mesma conta"},
        503: {"model": ErroTroca, "description": "Banco indisponível"},
    },
)
def esqueci_senha(dados: PedidoTroca, db: Session = Depends(get_db)):
    try:
        token = service.solicitar_redefinicao(db, str(dados.email))
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Serviço de autenticação indisponível") from None
    return {"token": token, "expira_em_minutos": Settings().SENHA_RECUPERACAO_MINUTOS}


@router.post(
    "/redefinir",
    status_code=204,
    summary="Definir a nova senha",
    description=(
        "Troca a senha com o token de POST /v1/senha/esqueci, encerra o pedido e os "
        "demais abertos, limpa o bloqueio por tentativas e revoga todas as sessões da conta."
    ),
    responses={
        400: {"model": ErroTroca, "description": "Pedido inválido, usado ou expirado"},
        422: {"description": "Senha fora das regras; a resposta omite os valores enviados"},
        503: {"model": ErroTroca, "description": "Banco indisponível"},
    },
)
def redefinir_senha(dados: NovaSenha, db: Session = Depends(get_db)) -> Response:
    try:
        service.redefinir_senha(db, dados.token, dados.senha)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Não foi possível trocar a senha agora") from None
    return Response(status_code=204)
