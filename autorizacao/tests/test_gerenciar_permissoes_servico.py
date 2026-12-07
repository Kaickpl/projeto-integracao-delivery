import runpy
import sys
from contextlib import contextmanager

import pytest
from sqlalchemy.dialects import postgresql

import src.core.database as database
from src import gerenciar_permissoes_servico as comando


class SessaoFalsa:
    def __init__(self):
        self.comandos = []
        self.commits = 0

    def execute(self, instrucao):
        self.comandos.append(instrucao)

    def commit(self):
        self.commits += 1


def preparar(monkeypatch, *args):
    sessao = SessaoFalsa()

    @contextmanager
    def fabrica():
        yield sessao

    monkeypatch.setattr(comando, "SessionLocal", fabrica)
    monkeypatch.setattr("sys.argv", ["gerenciar_permissoes_servico", *args])
    return sessao


def _params(instrucao):
    return instrucao.compile(dialect=postgresql.dialect()).params


def test_conceder_insere_cada_escopo_uma_vez(monkeypatch, capsys):
    sessao = preparar(
        monkeypatch,
        "conceder",
        "financeiro-worker",
        "https://perfis.test",
        "perfis:ler",
        "contas:ler",
        "perfis:ler",
    )

    assert comando.executar() == 0

    assert sessao.commits == 1
    assert all(instrucao.is_insert for instrucao in sessao.comandos)
    assert sorted(_params(instrucao)["escopo"] for instrucao in sessao.comandos) == [
        "contas:ler",
        "perfis:ler",
    ]
    assert {_params(instrucao)["client_id"] for instrucao in sessao.comandos} == {"financeiro-worker"}
    assert {_params(instrucao)["audiencia"] for instrucao in sessao.comandos} == {"https://perfis.test"}
    sql = str(sessao.comandos[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT DO NOTHING" in sql
    assert "Permissões concedidas para financeiro-worker" in capsys.readouterr().out


def test_remover_apaga_apenas_os_escopos_pedidos(monkeypatch, capsys):
    sessao = preparar(
        monkeypatch, "remover", "financeiro-worker", "https://perfis.test", "perfis:ler", "contas:ler"
    )

    assert comando.executar() == 0

    assert sessao.commits == 1
    [instrucao] = sessao.comandos
    assert instrucao.is_delete
    params = _params(instrucao)
    assert params["client_id_1"] == "financeiro-worker"
    assert params["audiencia_1"] == "https://perfis.test"
    assert sorted(params["escopo_1"]) == ["contas:ler", "perfis:ler"]
    assert "Permissões removidas para financeiro-worker" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        ("conceder", "worker com espaco", "https://perfis.test", "perfis:ler"),
        ("conceder", "worker/../admin", "https://perfis.test", "perfis:ler"),
        ("conceder", "w" * 121, "https://perfis.test", "perfis:ler"),
        ("conceder", "worker", "https://perfis.test", "perfis ler"),
        ("conceder", "worker", "https://perfis.test", 'perfis:"ler"'),
        ("remover", "worker", "https://perfis.test", "perfis\\ler"),
        ("remover", "worker", "https://perfis.test", "perfis:lér"),
        ("conceder", "worker", "https://perfis.test"),
        ("bloquear", "worker", "https://perfis.test", "perfis:ler"),
        (),
    ],
)
def test_argumentos_invalidos_nao_tocam_o_banco(monkeypatch, capsys, args):
    sessao = preparar(monkeypatch, *args)

    with pytest.raises(SystemExit) as erro:
        comando.executar()

    assert erro.value.code == 2
    assert sessao.comandos == []
    assert sessao.commits == 0
    assert capsys.readouterr().err


def test_modulo_pode_ser_executado_como_script(monkeypatch, capsys):
    sessao = SessaoFalsa()

    @contextmanager
    def fabrica():
        yield sessao

    monkeypatch.setattr(database, "SessionLocal", fabrica)
    monkeypatch.delitem(sys.modules, "src.gerenciar_permissoes_servico")
    monkeypatch.setattr(
        "sys.argv", ["gerenciar_permissoes_servico", "conceder", "worker", "https://perfis.test", "perfis:ler"]
    )

    with pytest.raises(SystemExit) as saida:
        runpy.run_module("src.gerenciar_permissoes_servico", run_name="__main__")

    assert saida.value.code == 0
    assert sessao.commits == 1
