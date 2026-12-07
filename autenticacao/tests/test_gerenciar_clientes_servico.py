from contextlib import contextmanager

import pytest

from src import gerenciar_clientes_servico as comando


class BancoFalso:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class RepositorioFalso:
    cliente = None
    erro_criacao = None
    segredo_criado = None
    desativado = None

    def __init__(self, _db):
        pass

    def buscar_para_gestao(self, _client_id):
        return type(self).cliente

    def criar(self, client_id, segredo):
        type(self).segredo_criado = (client_id, segredo)
        if type(self).erro_criacao:
            raise type(self).erro_criacao

    def trocar_segredo(self, cliente, segredo):
        type(self).segredo_criado = (cliente, segredo)

    def desativar(self, cliente):
        type(self).desativado = cliente


def preparar(monkeypatch, capsys, args):
    db = BancoFalso()
    RepositorioFalso.cliente = None
    RepositorioFalso.erro_criacao = None
    RepositorioFalso.segredo_criado = None
    RepositorioFalso.desativado = None

    @contextmanager
    def fabrica():
        yield db

    monkeypatch.setattr(comando, "obter_fabrica_sessoes", lambda: fabrica)
    monkeypatch.setattr(comando, "RepositorioClientesServico", RepositorioFalso)
    monkeypatch.setattr("sys.argv", ["gerenciar_clientes_servico", *args])
    return db


def test_criar_cliente_m2m_exibe_segredo_e_persiste(monkeypatch, capsys):
    db = preparar(monkeypatch, capsys, ["criar", "worker-teste"])

    assert comando.executar() == 0
    saida = capsys.readouterr().out
    assert "client_id: worker-teste" in saida
    assert "client_secret (exibido uma única vez):" in saida
    assert RepositorioFalso.segredo_criado[0] == "worker-teste"
    assert len(RepositorioFalso.segredo_criado[1]) > 40
    assert db.commits == 1


def test_rejeita_client_id_existente_ao_criar(monkeypatch, capsys):
    preparar(monkeypatch, capsys, ["criar", "worker-teste"])
    RepositorioFalso.cliente = object()

    with pytest.raises(SystemExit) as erro:
        comando.executar()

    assert erro.value.code == 2
    assert "já cadastrado" in capsys.readouterr().err


def test_rejeita_client_id_com_caracteres_invalidos(monkeypatch, capsys):
    preparar(monkeypatch, capsys, ["criar", "id inválido"])

    with pytest.raises(SystemExit) as erro:
        comando.executar()

    assert erro.value.code == 2
    assert "OAuth seguros" in capsys.readouterr().err


def test_rejeita_rotacao_de_cliente_inexistente(monkeypatch, capsys):
    preparar(monkeypatch, capsys, ["rotacionar", "inexistente"])

    with pytest.raises(SystemExit) as erro:
        comando.executar()

    assert erro.value.code == 2
    assert "cliente não encontrado" in capsys.readouterr().err


def test_rotacionar_segredo_e_desativar_cliente(monkeypatch, capsys):
    cliente = object()
    RepositorioFalso.cliente = cliente
    db = preparar(monkeypatch, capsys, ["rotacionar", "worker-teste"])
    RepositorioFalso.cliente = cliente

    assert comando.executar() == 0
    assert RepositorioFalso.segredo_criado[0] is cliente
    assert "novo client_secret" in capsys.readouterr().out
    assert db.commits == 1

    db = preparar(monkeypatch, capsys, ["desativar", "worker-teste"])
    RepositorioFalso.cliente = cliente
    assert comando.executar() == 0
    assert RepositorioFalso.desativado is cliente
    assert "desativado" in capsys.readouterr().out
    assert db.commits == 1
