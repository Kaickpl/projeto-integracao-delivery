from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.autorizacao import exigir_escopo_integracao_logistica
from src.core.permissoes import protegida
from src.modules.entregador import service
from src.modules.entregador.schemas import (
    EntregadorCreate,
    EntregadorIntegracaoLogisticaResponse,
    EntregadorResponse,
    EntregadorUpdate,
    StatusEntregadorUpdate,
)
from src.modules.perfil_usuario.entregador import StatusEntregador

router = APIRouter(prefix="/entregadores", tags=["entregadores"])
router_integracao = APIRouter(prefix="/v1/integracoes/logistica", tags=["integração Logística"])


@router_integracao.get(
    "/entregadores/{entregador_id}",
    response_model=EntregadorIntegracaoLogisticaResponse,
    summary="Consultar dados mínimos do entregador para a Frota",
    description="Exige token M2M com audiência de Perfis e escopo entregadores:ler_integracao.",
)
def obter_entregador_para_logistica(
    entregador_id: UUID,
    _claims: dict = Depends(exigir_escopo_integracao_logistica),
    db: Session = Depends(get_db),
):
    entregador = service.buscar_entregador(db, entregador_id)
    return {
        "id": entregador.id,
        "nome": entregador.nome,
        "telefone": entregador.telefone,
        "veiculo": entregador.tipo_veiculo.value.lower(),
        "placa": entregador.placa,
        "criadoEm": entregador.criado_em,
    }


@router.post("", response_model=EntregadorResponse, status_code=201)
def cadastrar_entregador(
    dados: EntregadorCreate,
    chave_idempotencia: UUID = Header(alias="Idempotency-Key"),
    db: Session = Depends(get_db),
):
    return service.cadastrar_entregador(db, dados, chave_idempotencia)


@router.get(
    "",
    response_model=list[EntregadorResponse],
    **protegida(qualquer="entregadores:listar"),
)
def listar_entregadores(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return service.listar_entregadores(db, skip=skip, limit=limit)


@router.get(
    "/status/{status_entregador}",
    response_model=list[EntregadorResponse],
    **protegida(qualquer="entregadores:listar"),
)
def listar_entregadores_por_status(
    status_entregador: StatusEntregador,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return service.listar_entregadores(db, status_entregador, skip, limit)


@router.get(
    "/{entregador_id}",
    response_model=EntregadorResponse,
    **protegida(
        qualquer="entregadores:listar",
        proprio="perfil:ler_proprio",
        dono="entregador_id",
    ),
)
def buscar_entregador(entregador_id: UUID, db: Session = Depends(get_db)):
    return service.buscar_entregador(db, entregador_id)


@router.patch(
    "/{entregador_id}",
    response_model=EntregadorResponse,
    **protegida(
        qualquer="perfis:editar_qualquer",
        proprio="perfil:editar_proprio",
        dono="entregador_id",
    ),
)
def editar_perfil(
    entregador_id: UUID, dados: EntregadorUpdate, db: Session = Depends(get_db)
):
    return service.atualizar_entregador(db, entregador_id, dados)


@router.patch(
    "/{entregador_id}/status",
    response_model=EntregadorResponse,
    **protegida(proprio="entregador:operar", dono="entregador_id"),
)
def alterar_status_entregador(
    entregador_id: UUID, dados: StatusEntregadorUpdate, db: Session = Depends(get_db)
):
    return service.alterar_status_entregador(db, entregador_id, dados.status_entregador)


@router.delete(
    "/{entregador_id}",
    status_code=204,
    **protegida(
        qualquer="perfis:remover_qualquer",
        proprio="perfil:remover_proprio",
        dono="entregador_id",
    ),
)
def apagar_conta(entregador_id: UUID, db: Session = Depends(get_db)):
    service.remover_entregador(db, entregador_id)
