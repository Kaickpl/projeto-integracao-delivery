from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.responses import Response

from src.core.database import get_db
from src.modules.recuperacao_senha import service

router = APIRouter(prefix="/v1/senha", tags=["Recuperação de senha"])

MENSAGEM_PEDIDO = "Se o e-mail estiver cadastrado, enviaremos um link para redefinir a senha."


class PedidoRedefinicao(BaseModel):
    email: EmailStr = Field(examples=["cliente@example.com"])

    @field_validator("email", mode="before")
    @classmethod
    def validar_comprimento_email(cls, email: object) -> object:
        if isinstance(email, str) and len(email) > 255:
            raise ValueError("E-mail deve ter até 255 caracteres")
        return email


class PedidoAceito(BaseModel):
    mensagem: str


class NovaSenha(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    # Mesmas regras do cadastro em Perfis.
    senha: str = Field(min_length=6, max_length=30, examples=["nova-senha-ficticia"])


class ErroRedefinicao(BaseModel):
    detail: str


@router.post(
    "/esqueci",
    status_code=202,
    response_model=PedidoAceito,
    summary="Pedir um link de redefinição de senha",
    description=(
        "Responde sempre 202 com a mesma mensagem, exista ou não o e-mail. Se existir, "
        "envia ao e-mail da credencial um link de uso único para SENHA_RECUPERACAO_URL, "
        "com o token no fragmento. Até 3 pedidos por conta a cada 15 minutos."
    ),
    responses={503: {"model": ErroRedefinicao, "description": "Banco indisponível"}},
)
def esqueci_senha(
    dados: PedidoRedefinicao,
    tarefas: BackgroundTasks,
    db: Session = Depends(get_db),
):
    try:
        pedido = service.solicitar_redefinicao(db, str(dados.email))
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Serviço de autenticação indisponível") from None
    if pedido is not None:
        # O e-mail sai depois da resposta: o tempo de resposta não revela se a conta existe.
        tarefas.add_task(service.enviar_link_por_email, pedido)
    return {"mensagem": MENSAGEM_PEDIDO}


@router.post(
    "/redefinir",
    status_code=204,
    summary="Definir uma nova senha com o link recebido",
    description=(
        "Troca a senha, invalida o link e os demais pedidos abertos, limpa o bloqueio "
        "por tentativas e revoga todas as sessões da conta."
    ),
    responses={
        400: {"model": ErroRedefinicao, "description": "Link inválido, usado ou expirado"},
        422: {"description": "Senha fora das regras; a resposta omite os valores enviados"},
        503: {"model": ErroRedefinicao, "description": "Banco indisponível"},
    },
)
def redefinir_senha(dados: NovaSenha, db: Session = Depends(get_db)) -> Response:
    try:
        service.redefinir_senha(db, dados.token, dados.senha)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Não foi possível redefinir a senha agora") from None
    return Response(status_code=204)
