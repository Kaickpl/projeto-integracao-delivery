from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from src.core.exceptions import AcaoNaoPermitida, DadosInvalidos, PerfilNaoEncontrado
from src.modules.entregador import service
from src.modules.entregador.schemas import (
    MENSAGEM_VEICULO_SEM_DOCUMENTOS,
    EntregadorCreate,
    EntregadorUpdate,
)
from src.modules.perfil_usuario.entregador import (
    Entregador,
    StatusEntregador,
    TipoVeiculo,
)
from src.modules.perfil_usuario.perfil import StatusConta, TipoPerfil
from tests.modules.entregador.conftest import CNH_VALIDA, CPF_VALIDO


class BancoFalso:
    def __init__(self, entregador=None, lista=()):
        self.entregador = entregador
        self.lista = list(lista)
        self.buscas = []
        self.consultas = []
        self.atualizados = []

    def get(self, modelo, chave):
        self.buscas.append((modelo, chave))
        return self.entregador

    def scalars(self, stmt):
        self.consultas.append(stmt)
        return iter(self.lista)

    def refresh(self, obj):
        self.atualizados.append(obj)


def entregador_salvo(**campos):
    base = dict(
        id=uuid4(),
        status=StatusConta.ATIVO,
        tipo_veiculo=TipoVeiculo.MOTO,
        placa="ABC1D23",
        cnh=CNH_VALIDA,
        status_entregador=StatusEntregador.INATIVO,
        telefone="81988887777",
    )
    return SimpleNamespace(**{**base, **campos})


def sql(stmt):
    compilado = stmt.compile(dialect=postgresql.dialect())
    return str(compilado), compilado.params


@pytest.fixture
def salvar(monkeypatch):
    chamadas = []
    monkeypatch.setattr(service, "salvar_alteracoes", lambda db: chamadas.append(db))
    return chamadas


@pytest.fixture
def remocoes(monkeypatch):
    chamadas = []
    monkeypatch.setattr(service, "remover_cadastro", lambda *args: chamadas.append(args))
    return chamadas


@pytest.fixture
def provisionamento(monkeypatch):
    capturado = {}

    def falso(db, entregador, **kwargs):
        capturado["entregador"] = entregador
        capturado["kwargs"] = kwargs
        return entregador

    monkeypatch.setattr(service, "provisionar_cadastro", falso)
    return capturado


def dados_de_cadastro(**extras):
    base = dict(
        nome="João Entregador",
        cpf_cnpj="529.982.247-25",
        data_nascimento=date(1995, 8, 20),
        email="joao@exemplo.com",
        senha="senha123",
        telefone="81988887777",
        tipo_veiculo=TipoVeiculo.MOTO,
        placa="abc-1d23",
        cnh=CNH_VALIDA,
    )
    return EntregadorCreate(**{**base, **extras})


# ------------------------------------------------------- cadastrar_entregador


def test_cadastrar_monta_entregador_ativo_e_offline(provisionamento):
    resultado = service.cadastrar_entregador(BancoFalso(), dados_de_cadastro(), uuid4())

    entregador = provisionamento["entregador"]
    assert resultado is entregador
    assert isinstance(entregador, Entregador)
    assert entregador.tipo == TipoPerfil.ENTREGADOR
    # Não depende de aprovação, mas começa sem receber entregas.
    assert entregador.status == StatusConta.ATIVO
    assert entregador.status_entregador == StatusEntregador.INATIVO
    assert entregador.cpf_cnpj == CPF_VALIDO
    assert entregador.placa == "ABC1D23"
    assert entregador.cnh == CNH_VALIDA
    assert entregador.data_nascimento == date(1995, 8, 20)


def test_cadastrar_provisiona_sem_vazar_senha(provisionamento):
    chave = uuid4()

    service.cadastrar_entregador(BancoFalso(), dados_de_cadastro(), chave)

    kwargs = provisionamento["kwargs"]
    assert kwargs["senha"] == "senha123"
    assert kwargs["role"] == "ENTREGADOR"
    assert kwargs["chave_idempotencia"] == chave
    assert "senha" not in kwargs["dados_cadastro"]
    assert kwargs["dados_cadastro"]["placa"] == "ABC1D23"
    assert not hasattr(provisionamento["entregador"], "senha")


# --------------------------------------------------------- buscar_entregador


def test_buscar_retorna_o_entregador():
    entregador = entregador_salvo()
    db = BancoFalso(entregador)

    assert service.buscar_entregador(db, entregador.id) is entregador
    assert db.buscas == [(Entregador, entregador.id)]


def test_buscar_inexistente_ou_de_outro_tipo_levanta_404():
    with pytest.raises(PerfilNaoEncontrado, match="Entregador não encontrado"):
        service.buscar_entregador(BancoFalso(None), uuid4())


# ------------------------------------------------------- listar_entregadores


def test_listar_sem_status_traz_todos_paginados():
    entregadores = [entregador_salvo(), entregador_salvo()]
    db = BancoFalso(lista=entregadores)

    resultado = service.listar_entregadores(db, skip=10, limit=5)

    assert resultado == entregadores
    texto, params = sql(db.consultas[0])
    assert "status_entregador =" not in texto
    assert "ORDER BY perfis.criado_em" in texto
    assert params["param_1"] == 5
    assert params["param_2"] == 10


def test_listar_filtra_por_status():
    db = BancoFalso(lista=[])

    service.listar_entregadores(db, StatusEntregador.DISPONIVEL)

    texto, params = sql(db.consultas[0])
    assert "entregadores.status_entregador =" in texto
    assert StatusEntregador.DISPONIVEL in params.values()
    assert params["param_1"] == 50
    assert params["param_2"] == 0


# ------------------------------------------------------ atualizar_entregador


def test_atualizar_altera_so_campos_enviados(salvar):
    entregador = entregador_salvo()
    db = BancoFalso(entregador)

    resultado = service.atualizar_entregador(
        db, entregador.id, EntregadorUpdate(telefone="81977776666")
    )

    assert resultado is entregador
    assert entregador.telefone == "81977776666"
    assert entregador.placa == "ABC1D23"
    assert salvar == [db]
    assert db.atualizados == [entregador]


def test_atualizar_troca_para_bicicleta_e_apaga_documentos(salvar):
    entregador = entregador_salvo()

    service.atualizar_entregador(
        BancoFalso(entregador),
        entregador.id,
        EntregadorUpdate(tipo_veiculo=TipoVeiculo.BICICLETA, placa=None, cnh=None),
    )

    assert entregador.tipo_veiculo == TipoVeiculo.BICICLETA
    assert entregador.placa is None
    assert entregador.cnh is None
    assert len(salvar) == 1


@pytest.mark.parametrize(
    "atual, alteracao",
    [
        # Moto com documentos: apagar a placa deixaria o veículo irregular.
        ({}, {"placa": None}),
        ({}, {"cnh": None}),
        # Bicicleta sem documentos virando moto sem informar placa e CNH.
        (
            {"tipo_veiculo": TipoVeiculo.BICICLETA, "placa": None, "cnh": None},
            {"tipo_veiculo": TipoVeiculo.MOTO},
        ),
        # Informou só a placa; a CNH continua faltando.
        (
            {"tipo_veiculo": TipoVeiculo.BICICLETA, "placa": None, "cnh": None},
            {"tipo_veiculo": TipoVeiculo.CARRO, "placa": "ABC1234"},
        ),
    ],
    ids=["moto-sem-placa", "moto-sem-cnh", "bicicleta-vira-moto", "carro-sem-cnh"],
)
def test_atualizar_confere_o_veiculo_como_vai_ficar(salvar, atual, alteracao):
    entregador = entregador_salvo(**atual)
    antes = vars(entregador).copy()

    with pytest.raises(DadosInvalidos, match=MENSAGEM_VEICULO_SEM_DOCUMENTOS):
        service.atualizar_entregador(
            BancoFalso(entregador), entregador.id, EntregadorUpdate(**alteracao)
        )

    assert vars(entregador) == antes
    assert salvar == []


def test_atualizar_bicicleta_vira_moto_com_documentos(salvar):
    entregador = entregador_salvo(tipo_veiculo=TipoVeiculo.BICICLETA, placa=None, cnh=None)

    service.atualizar_entregador(
        BancoFalso(entregador),
        entregador.id,
        EntregadorUpdate(tipo_veiculo=TipoVeiculo.MOTO, placa="ABC1234", cnh=CNH_VALIDA),
    )

    assert (entregador.tipo_veiculo, entregador.placa, entregador.cnh) == (
        TipoVeiculo.MOTO,
        "ABC1234",
        CNH_VALIDA,
    )


def test_atualizar_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.atualizar_entregador(BancoFalso(None), uuid4(), EntregadorUpdate(nome="Novo"))

    assert salvar == []


# -------------------------------------------------- alterar_status_entregador


@pytest.mark.parametrize("novo", list(StatusEntregador))
def test_conta_ativa_pode_ir_para_qualquer_status(salvar, novo):
    entregador = entregador_salvo()
    db = BancoFalso(entregador)

    resultado = service.alterar_status_entregador(db, entregador.id, novo)

    assert resultado is entregador
    assert entregador.status_entregador == novo
    assert salvar == [db]
    assert db.atualizados == [entregador]


@pytest.mark.parametrize("conta", [StatusConta.SUSPENSO, StatusConta.PENDENTE_APROVACAO])
@pytest.mark.parametrize("novo", [StatusEntregador.DISPONIVEL, StatusEntregador.OCUPADO])
def test_conta_nao_ativa_nao_recebe_entregas(salvar, conta, novo):
    entregador = entregador_salvo(status=conta)

    with pytest.raises(AcaoNaoPermitida, match="conta ativa"):
        service.alterar_status_entregador(BancoFalso(entregador), entregador.id, novo)

    assert entregador.status_entregador == StatusEntregador.INATIVO
    assert salvar == []


def test_conta_suspensa_ainda_pode_ficar_offline(salvar):
    entregador = entregador_salvo(
        status=StatusConta.SUSPENSO, status_entregador=StatusEntregador.DISPONIVEL
    )

    service.alterar_status_entregador(
        BancoFalso(entregador), entregador.id, StatusEntregador.INATIVO
    )

    assert entregador.status_entregador == StatusEntregador.INATIVO
    assert len(salvar) == 1


def test_alterar_status_de_inexistente_levanta_404(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.alterar_status_entregador(BancoFalso(None), uuid4(), StatusEntregador.INATIVO)


# -------------------------------------------------------- remover_entregador


@pytest.mark.parametrize("status", [StatusEntregador.INATIVO, StatusEntregador.DISPONIVEL])
def test_remover_chama_remover_cadastro_com_mensagem(remocoes, status):
    entregador = entregador_salvo(status_entregador=status)
    db = BancoFalso(entregador)

    service.remover_entregador(db, entregador.id)

    assert len(remocoes) == 1
    assert remocoes[0][:2] == (db, entregador)
    assert "dados vinculados a este entregador" in remocoes[0][2]


def test_nao_remove_durante_uma_entrega(remocoes):
    entregador = entregador_salvo(status_entregador=StatusEntregador.OCUPADO)

    with pytest.raises(AcaoNaoPermitida, match="durante uma entrega"):
        service.remover_entregador(BancoFalso(entregador), entregador.id)

    assert remocoes == []


def test_remover_inexistente_levanta_404(remocoes):
    with pytest.raises(PerfilNaoEncontrado):
        service.remover_entregador(BancoFalso(None), uuid4())

    assert remocoes == []
