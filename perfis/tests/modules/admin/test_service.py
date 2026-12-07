from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.core.exceptions import AcaoNaoPermitida, PerfilNaoEncontrado
from src.modules.admin import service
from src.modules.admin.schemas import AdminCreate, PerfilAdminUpdate
from src.modules.perfil_usuario.entregador import Entregador, StatusEntregador
from src.modules.perfil_usuario.loja import Loja, StatusFuncionamento
from src.modules.perfil_usuario.perfil import StatusConta, TipoPerfil


class BancoFalso:
    def __init__(self, perfil=None, total=None, lista=None):
        self.perfil = perfil
        self.total = total
        self.lista = lista or []
        self.statements = []
        self.atualizados = []
        self.consultas_scalar = 0

    def get(self, _modelo, _id):
        return self.perfil

    def scalar(self, _stmt):
        self.consultas_scalar += 1
        return self.total

    def scalars(self, stmt):
        self.statements.append(stmt)
        return iter(self.lista)

    def refresh(self, obj):
        self.atualizados.append(obj)


@pytest.fixture
def salvar(monkeypatch):
    chamadas = []
    monkeypatch.setattr(service, "salvar_alteracoes", lambda db: chamadas.append(db))
    return chamadas


# ------------------------------------------------------------ buscar_perfil


def test_buscar_perfil_retorna_o_perfil():
    perfil = SimpleNamespace(id=uuid4())

    assert service.buscar_perfil(BancoFalso(perfil), perfil.id) is perfil


def test_buscar_perfil_inexistente_levanta_erro():
    with pytest.raises(PerfilNaoEncontrado):
        service.buscar_perfil(BancoFalso(None), uuid4())


# ------------------------------------------------------------ listar_perfis


def test_listar_perfis_devolve_lista_e_aplica_paginacao():
    itens = [SimpleNamespace(), SimpleNamespace()]
    db = BancoFalso(lista=itens)

    resultado = service.listar_perfis(db, skip=5, limit=10)

    assert resultado == itens
    valores = list(db.statements[0].compile().params.values())
    assert 5 in valores and 10 in valores


def test_listar_perfis_filtra_por_tipo_e_status():
    tipo, status = TipoPerfil.ADMIN, StatusConta.ATIVO
    db = BancoFalso()

    service.listar_perfis(db, tipo=tipo, status=status)

    valores = list(db.statements[0].compile().params.values())
    assert tipo in valores and status in valores


def test_listar_perfis_sem_filtros_nao_filtra():
    db = BancoFalso()

    service.listar_perfis(db)

    assert "WHERE" not in str(db.statements[0])


# -------------------------------------------------------------- criar_admin


def test_criar_admin_provisiona_sem_vazar_senha(monkeypatch):
    capturado = {}

    def falso(db, admin, **kwargs):
        capturado["admin"] = admin
        capturado["kwargs"] = kwargs
        return admin

    monkeypatch.setattr(service, "provisionar_cadastro", falso)
    dados = AdminCreate(
        nome="Novo Admin",
        cpf_cnpj="529.982.247-25",
        email="novo@exemplo.com",
        senha="senha123",
        telefone="81999999999",
        data_nascimento=date(1990, 1, 15),
    )
    chave = uuid4()

    resultado = service.criar_admin(BancoFalso(), dados, chave)

    kwargs = capturado["kwargs"]
    assert resultado is capturado["admin"]
    assert capturado["admin"].status == StatusConta.ATIVO
    assert capturado["admin"].cpf_cnpj == "52998224725"
    assert kwargs["senha"] == "senha123"
    assert kwargs["role"] == "ADMIN"
    assert kwargs["chave_idempotencia"] == chave
    assert "senha" not in kwargs["dados_cadastro"]


# ---------------------------------------------------------- atualizar_perfil


def test_atualizar_perfil_altera_so_campos_enviados(salvar):
    perfil = SimpleNamespace(id=uuid4(), nome="Antigo", telefone="81911112222")
    db = BancoFalso(perfil)

    resultado = service.atualizar_perfil(db, perfil.id, PerfilAdminUpdate(nome="Novo Nome"))

    assert resultado is perfil
    assert perfil.nome == "Novo Nome"
    assert perfil.telefone == "81911112222"
    assert salvar == [db]
    assert db.atualizados == [perfil]


def test_atualizar_perfil_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.atualizar_perfil(BancoFalso(None), uuid4(), PerfilAdminUpdate(nome="Novo Nome"))

    assert salvar == []


# ------------------------------------------------------------ alterar_status

STATUS_INATIVOS = [s for s in StatusConta if s != StatusConta.ATIVO]


@pytest.mark.parametrize("novo_status", STATUS_INATIVOS)
def test_desativar_loja_fecha_a_loja(salvar, novo_status):
    loja = Loja()
    loja.status_funcionamento = next(s for s in StatusFuncionamento if s != StatusFuncionamento.FECHADO)

    service.alterar_status(BancoFalso(loja), uuid4(), novo_status)

    assert loja.status == novo_status
    assert loja.status_funcionamento == StatusFuncionamento.FECHADO
    assert len(salvar) == 1


@pytest.mark.parametrize("novo_status", STATUS_INATIVOS)
def test_desativar_entregador_deixa_inativo(salvar, novo_status):
    entregador = Entregador()
    entregador.status_entregador = next(s for s in StatusEntregador if s != StatusEntregador.INATIVO)

    service.alterar_status(BancoFalso(entregador), uuid4(), novo_status)

    assert entregador.status == novo_status
    assert entregador.status_entregador == StatusEntregador.INATIVO


def test_reativar_loja_nao_reabre_automaticamente(salvar):
    loja = Loja()
    loja.status_funcionamento = StatusFuncionamento.FECHADO

    service.alterar_status(BancoFalso(loja), uuid4(), StatusConta.ATIVO)

    assert loja.status == StatusConta.ATIVO
    assert loja.status_funcionamento == StatusFuncionamento.FECHADO


def test_reativar_entregador_nao_muda_disponibilidade(salvar):
    entregador = Entregador()
    entregador.status_entregador = StatusEntregador.INATIVO

    service.alterar_status(BancoFalso(entregador), uuid4(), StatusConta.ATIVO)

    assert entregador.status_entregador == StatusEntregador.INATIVO


def test_alterar_status_de_perfil_comum_so_muda_status(salvar):
    perfil = SimpleNamespace(status=StatusConta.ATIVO)
    db = BancoFalso(perfil)

    service.alterar_status(db, uuid4(), STATUS_INATIVOS[0])

    assert perfil.status == STATUS_INATIVOS[0]
    assert db.atualizados == [perfil]


def test_alterar_status_inexistente_levanta_erro(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.alterar_status(BancoFalso(None), uuid4(), StatusConta.ATIVO)

    assert salvar == []


# ----------------------------------------------------------- remover_perfil


@pytest.fixture
def remocoes(monkeypatch):
    chamadas = []
    monkeypatch.setattr(service, "remover_cadastro", lambda *args: chamadas.append(args))
    return chamadas


def test_remover_ultimo_admin_e_bloqueado(remocoes):
    perfil = SimpleNamespace(tipo=TipoPerfil.ADMIN)

    with pytest.raises(AcaoNaoPermitida):
        service.remover_perfil(BancoFalso(perfil, total=1), uuid4())

    assert remocoes == []


def test_remover_admin_com_outros_admins_remove(remocoes):
    perfil = SimpleNamespace(tipo=TipoPerfil.ADMIN)
    db = BancoFalso(perfil, total=2)

    service.remover_perfil(db, uuid4())

    assert len(remocoes) == 1
    assert remocoes[0][:2] == (db, perfil)


def test_remover_perfil_nao_admin_nao_conta_admins(remocoes):
    tipo = next(t for t in TipoPerfil if t != TipoPerfil.ADMIN)
    perfil = SimpleNamespace(tipo=tipo)
    db = BancoFalso(perfil)

    service.remover_perfil(db, uuid4())

    assert db.consultas_scalar == 0
    assert len(remocoes) == 1


def test_remover_perfil_inexistente_levanta_erro(remocoes):
    with pytest.raises(PerfilNaoEncontrado):
        service.remover_perfil(BancoFalso(None), uuid4())

    assert remocoes == []