from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.responses import Response

from src.core.database import get_db
from src.modules.recuperacao_senha import service

router = APIRouter(prefix="/v1/senha", tags=["Recuperação de senha"])


MENSAGEM_PEDIDO = "Se o e-mail estiver cadastrado, enviaremos um link para redefinir a senha."


class PedidoTroca(BaseModel):
    email: EmailStr = Field(examples=["cliente@example.com"])

    @field_validator("email", mode="before")
    @classmethod
    def validar_comprimento_email(cls, email: object) -> object:
        if isinstance(email, str) and len(email) > 255:
            raise ValueError("E-mail deve ter até 255 caracteres")
        return email


class PedidoAceito(BaseModel):
    mensagem: str = Field(examples=[MENSAGEM_PEDIDO])


class NovaSenha(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    # Mesmas regras do cadastro em Perfis.
    senha: str = Field(min_length=6, max_length=30, examples=["nova-senha-ficticia"])


class ErroTroca(BaseModel):
    detail: str


@router.post(
    "/esqueci",
    status_code=202,
    response_model=PedidoAceito,
    summary="Pedir um link de redefinição de senha",
    description=(
        "Responde com a mesma mensagem para e-mails cadastrados, desconhecidos ou no limite. "
        "O link de uso único é enviado somente ao e-mail cadastrado. A validade padrão é de "
        "10 minutos e o limite é de 5 pedidos por conta em 15 minutos."
    ),
    responses={503: {"model": ErroTroca, "description": "Banco indisponível"}},
)
def esqueci_senha(
    dados: PedidoTroca,
    tarefas: BackgroundTasks,
    resposta: Response,
    db: Session = Depends(get_db),
) -> PedidoAceito:
    try:
        pedido = service.solicitar_redefinicao(db, str(dados.email))
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "Serviço de autenticação indisponível") from None
    if pedido is not None:
        tarefas.add_task(service.enviar_link_por_email, pedido)
    resposta.headers["Cache-Control"] = "no-store"
    return PedidoAceito(mensagem=MENSAGEM_PEDIDO)


@router.post(
    "/redefinir",
    status_code=204,
    summary="Definir a nova senha",
    description=(
        "Troca a senha com o token do link recebido por e-mail, encerra o pedido e os "
        "demais abertos, limpa o bloqueio por tentativas e revoga todas as sessões da conta."
    ),
    responses={
        400: {"model": ErroTroca, "description": "Pedido inválido, usado ou expirado"},
        422: {"description": "Campos fora das regras, com os valores enviados omitidos"},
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
