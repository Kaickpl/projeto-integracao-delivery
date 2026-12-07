from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.core.exceptions import PerfilNaoEncontrado
from src.modules.cliente import service
from src.modules.cliente.schemas import ClienteCreate, ClienteUpdate
from src.modules.perfil_usuario.endereco import Endereco
from src.modules.perfil_usuario.perfil import StatusConta, TipoPerfil


class BancoFalso:
    def __init__(self, cliente=None):
        self.cliente = cliente
        self.consultas = []
        self.atualizados = []

    def scalar(self, stmt):
        self.consultas.append(stmt)
        return self.cliente

    def refresh(self, obj):
        self.atualizados.append(obj)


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

    def falso(db, cliente, **kwargs):
        capturado["cliente"] = cliente
        capturado["kwargs"] = kwargs
        return cliente

    monkeypatch.setattr(service, "provisionar_cadastro", falso)
    return capturado


def dados_de_cadastro(**extras):
    base = dict(
        nome="Maria Cliente",
        cpf="529.982.247-25",
        data_nascimento=date(1990, 1, 15),
        email="maria@exemplo.com",
        senha="senha123",
        telefone="81999999999",
    )
    return ClienteCreate(**base, **extras)


# --------------------------------------------------------- cadastrar_cliente


def test_cadastrar_monta_cliente_ativo_com_cpf_limpo(provisionamento):
    chave = uuid4()

    resultado = service.cadastrar_cliente(BancoFalso(), dados_de_cadastro(), chave)

    cliente = provisionamento["cliente"]
    assert resultado is cliente
    assert cliente.tipo == TipoPerfil.CLIENTE
    assert cliente.status == StatusConta.ATIVO  # clientes não passam por análise
    assert cliente.cpf_cnpj == "52998224725"
    assert cliente.email == "maria@exemplo.com"
    assert cliente.nome == "Maria Cliente"
    assert cliente.endereco is None


def test_cadastrar_provisiona_sem_vazar_senha(provisionamento):
    chave = uuid4()

    service.cadastrar_cliente(BancoFalso(), dados_de_cadastro(), chave)

    kwargs = provisionamento["kwargs"]
    assert kwargs["senha"] == "senha123"
    assert kwargs["role"] == "CLIENTE"
    assert kwargs["chave_idempotencia"] == chave
    assert "senha" not in kwargs["dados_cadastro"]


def test_cadastrar_com_endereco_cria_o_endereco(provisionamento, endereco_payload):
    dados = dados_de_cadastro(endereco=endereco_payload)

    service.cadastrar_cliente(BancoFalso(), dados, uuid4())

    assert isinstance(provisionamento["cliente"].endereco, Endereco)


# ------------------------------------------------------------ buscar_cliente


def test_buscar_retorna_o_cliente():
    cliente = SimpleNamespace(id=uuid4())
    db = BancoFalso(cliente)

    assert service.buscar_cliente(db, cliente.id) is cliente
    assert len(db.consultas) == 1


def test_buscar_inexistente_levanta_erro():
    with pytest.raises(PerfilNaoEncontrado):
        service.buscar_cliente(BancoFalso(None), uuid4())


# ---------------------------------------------------------- atualizar_cliente


def test_atualizar_altera_so_campos_enviados(salvar):
    cliente = SimpleNamespace(nome="Antigo", telefone="81911112222", endereco=None)
    db = BancoFalso(cliente)

    resultado = service.atualizar_cliente(db, uuid4(), ClienteUpdate(nome="Nome Novo"))

    assert resultado is cliente
    assert cliente.nome == "Nome Novo"
    assert cliente.telefone == "81911112222"
    assert salvar == [db]
    assert db.atualizados == [cliente]


def test_atualizar_sem_alteracoes_nao_salva(salvar):
    cliente = SimpleNamespace(nome="Antigo", endereco=None)
    db = BancoFalso(cliente)

    resultado = service.atualizar_cliente(db, uuid4(), ClienteUpdate())

    assert resultado is cliente
    assert salvar == []
    assert db.atualizados == []


def test_atualizar_substitui_o_endereco(salvar, endereco_payload):
    cliente = SimpleNamespace(nome="Antigo", endereco=None)

    service.atualizar_cliente(
        BancoFalso(cliente), uuid4(), ClienteUpdate(endereco=endereco_payload)
    )

    assert isinstance(cliente.endereco, Endereco)
    assert len(salvar) == 1


def test_atualizar_endereco_null_remove_o_endereco(salvar):
    cliente = SimpleNamespace(nome="Antigo", endereco="endereco-antigo")

    service.atualizar_cliente(BancoFalso(cliente), uuid4(), ClienteUpdate(endereco=None))

    assert cliente.endereco is None
    assert len(salvar) == 1


def test_atualizar_sem_enviar_endereco_nao_mexe_nele(salvar):
    cliente = SimpleNamespace(nome="Antigo", endereco="endereco-atual")

    service.atualizar_cliente(BancoFalso(cliente), uuid4(), ClienteUpdate(nome="Novo Nome"))

    assert cliente.endereco == "endereco-atual"


def test_atualizar_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.atualizar_cliente(BancoFalso(None), uuid4(), ClienteUpdate(nome="Novo Nome"))

    assert salvar == []


# ------------------------------------------------------------ remover_cliente


def test_remover_chama_remover_cadastro_com_mensagem(remocoes):
    cliente = SimpleNamespace(id=uuid4())
    db = BancoFalso(cliente)

    service.remover_cliente(db, cliente.id)

    assert len(remocoes) == 1
    assert remocoes[0][:2] == (db, cliente)
    assert "Não foi possível excluir a conta" in remocoes[0][2]


def test_remover_inexistente_levanta_erro(remocoes):
    with pytest.raises(PerfilNaoEncontrado):
        service.remover_cliente(BancoFalso(None), uuid4())

    assert remocoes == []