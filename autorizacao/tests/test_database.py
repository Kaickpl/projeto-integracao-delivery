import src.core.database as database


class SessaoFalsa:
    fechada = False

    def close(self):
        self.fechada = True


def test_get_db_fecha_a_sessao_ao_fim_da_requisicao(monkeypatch):
    sessao = SessaoFalsa()
    monkeypatch.setattr(database, "SessionLocal", lambda: sessao)

    dependencia = database.get_db()
    assert next(dependencia) is sessao
    assert not sessao.fechada

    dependencia.close()
    assert sessao.fechada


def test_get_db_fecha_a_sessao_mesmo_com_erro(monkeypatch):
    sessao = SessaoFalsa()
    monkeypatch.setattr(database, "SessionLocal", lambda: sessao)

    dependencia = database.get_db()
    next(dependencia)
    try:
        dependencia.throw(RuntimeError("falha na rota"))
    except RuntimeError:
        pass

    assert sessao.fechada


def test_modelos_ficam_no_schema_autorizacao():
    assert database.Base.metadata.schema == "autorizacao"
    assert {tabela.schema for tabela in database.Base.metadata.tables.values()} == {"autorizacao"}
