from datetime import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.functions import now

from src.core.exceptions import AcaoNaoPermitida, DadosInvalidos, PerfilNaoEncontrado
from src.modules.loja import service
from src.modules.loja.schemas import (
    MENSAGEM_TEMPO_ESTIMADO,
    HorariosUpdate,
    LojaCreate,
    LojaInformacoesUpdate,
    LojaPerfilUpdate,
)
from src.modules.perfil_usuario.endereco import Endereco
from src.modules.perfil_usuario.horario_funcionamento import (
    DiaSemana,
    HorarioFuncionamento,
)
from src.modules.perfil_usuario.loja import CategoriaLoja, Loja, StatusFuncionamento
from src.modules.perfil_usuario.perfil import StatusConta, TipoPerfil
from tests.modules.loja.conftest import CNPJ_VALIDO


class BancoFalso:
    def __init__(self, loja=None, lista=()):
        self.loja = loja
        self.lista = list(lista)
        self.buscas = []
        self.consultas = []
        self.atualizados = []
        self.eventos = []

    def get(self, modelo, chave):
        self.buscas.append((modelo, chave))
        return self.loja

    def scalars(self, stmt):
        self.consultas.append(stmt)
        return iter(self.lista)

    def flush(self):
        self.eventos.append(("flush", list(self.loja.horarios)))

    def refresh(self, obj):
        self.atualizados.append(obj)


def loja_salva(**campos):
    base = dict(
        id=uuid4(),
        nome="Pizzaria do Zé",
        status=StatusConta.ATIVO,
        status_funcionamento=StatusFuncionamento.FECHADO,
        descricao="A melhor pizza",
        url_imagem=None,
        categoria=CategoriaLoja.PIZZARIA,
        taxa_entrega=590,
        tempo_estimado_min=30,
        tempo_estimado_max=50,
        endereco=SimpleNamespace(numero="100", bairro="Centro", cidade="Garanhuns", uf="PE"),
        horarios=[],
        atualizado_em="antes",
    )
    return SimpleNamespace(**{**base, **campos})


def sql(stmt):
    compilado = stmt.compile(dialect=postgresql.dialect())
    return str(compilado), compilado.params


def foi_salva(loja, db, salvar):
    """_salvar: marca atualizado_em com now() no banco, faz commit e recarrega."""
    return (
        isinstance(loja.atualizado_em, now)
        and salvar == [db]
        and db.atualizados == [loja]
    )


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

    def falso(db, loja, **kwargs):
        capturado["loja"] = loja
        capturado["kwargs"] = kwargs
        return loja

    monkeypatch.setattr(service, "provisionar_cadastro", falso)
    return capturado


# --------------------------------------------------------------- cadastrar_loja


def test_cadastrar_monta_loja_ativa_e_fechada(provisionamento, loja_create_payload):
    resultado = service.cadastrar_loja(BancoFalso(), LojaCreate(**loja_create_payload), uuid4())

    loja = provisionamento["loja"]
    assert resultado is loja
    assert isinstance(loja, Loja)
    assert loja.tipo == TipoPerfil.LOJA
    assert loja.status == StatusConta.ATIVO
    assert loja.status_funcionamento == StatusFuncionamento.FECHADO
    assert loja.cpf_cnpj == CNPJ_VALIDO
    # Pedido mínimo é do Catálogo; Perfis grava zero.
    assert loja.valor_minimo_pedido == 0


def test_cadastrar_cria_o_endereco_da_loja(provisionamento, loja_create_payload):
    service.cadastrar_loja(BancoFalso(), LojaCreate(**loja_create_payload), uuid4())

    endereco = provisionamento["loja"].endereco
    assert isinstance(endereco, Endereco)
    assert (endereco.cep, endereco.cidade, endereco.uf) == ("55290000", "Garanhuns", "PE")


def test_cadastrar_provisiona_sem_vazar_senha(provisionamento, loja_create_payload):
    chave = uuid4()

    service.cadastrar_loja(BancoFalso(), LojaCreate(**loja_create_payload), chave)

    kwargs = provisionamento["kwargs"]
    assert kwargs["senha"] == "senha123"
    assert kwargs["role"] == "LOJA"
    assert kwargs["chave_idempotencia"] == chave
    assert "senha" not in kwargs["dados_cadastro"]
    assert kwargs["dados_cadastro"]["endereco"]["cep"] == "55290000"


# ----------------------------------------------------------------- buscar_loja


def test_buscar_loja_retorna_a_loja():
    loja = loja_salva()
    db = BancoFalso(loja)

    assert service.buscar_loja(db, loja.id) is loja
    assert db.buscas == [(Loja, loja.id)]


def test_buscar_loja_inexistente_levanta_404():
    with pytest.raises(PerfilNaoEncontrado, match="Loja não encontrada"):
        service.buscar_loja(BancoFalso(None), uuid4())


# ---------------------------------------------------------------- buscar_lojas


def test_buscar_lojas_sem_filtros_so_traz_ativas_abertas_primeiro():
    lojas = [loja_salva(), loja_salva()]
    db = BancoFalso(lista=lojas)

    assert service.buscar_lojas(db) == lojas

    texto, params = sql(db.consultas[0])
    assert "perfis.status = %(status_1)s" in texto
    assert params["status_1"] == StatusConta.ATIVO
    assert "ORDER BY CASE WHEN (lojas.status_funcionamento" in texto
    assert params["status_funcionamento_1"] == StatusFuncionamento.ABERTO
    assert "JOIN enderecos" not in texto
    assert "ILIKE" not in texto
    assert (params["param_3"], params["param_4"]) == (50, 0)


def test_buscar_lojas_aplica_todos_os_filtros():
    db = BancoFalso(lista=[])

    service.buscar_lojas(
        db,
        nome="pizza",
        categoria=CategoriaLoja.PIZZARIA,
        status_funcionamento=StatusFuncionamento.ABERTO,
        cidade="garanhuns",
        bairro="centro",
        skip=10,
        limit=5,
    )

    texto, params = sql(db.consultas[0])
    assert "JOIN enderecos ON enderecos.id = lojas.endereco_id" in texto
    assert params["nome_1"] == "pizza"
    assert params["categoria_1"] == CategoriaLoja.PIZZARIA
    assert params["status_funcionamento_1"] == StatusFuncionamento.ABERTO
    assert params["cidade_1"] == "garanhuns"
    assert params["bairro_1"] == "centro"
    assert (params["param_3"], params["param_4"]) == (5, 10)
    assert texto.count("ILIKE") == 3


def test_buscar_lojas_trata_coringas_do_nome_como_texto():
    db = BancoFalso(lista=[])

    service.buscar_lojas(db, nome="50%_off")

    texto, params = sql(db.consultas[0])
    assert params["nome_1"] == "50/%/_off"
    assert "ESCAPE '/'" in texto


@pytest.mark.parametrize("filtro", [{"cidade": "Garanhuns"}, {"bairro": "Centro"}])
def test_buscar_lojas_por_cidade_ou_bairro_junta_o_endereco(filtro):
    db = BancoFalso(lista=[])

    service.buscar_lojas(db, **filtro)

    texto, params = sql(db.consultas[0])
    assert texto.count("JOIN enderecos") == 1
    assert texto.count("ILIKE") == 1
    assert list(filtro.values())[0] in params.values()


# ------------------------------------------------------------ atualizar_perfil


def test_atualizar_perfil_altera_so_campos_enviados(salvar):
    loja = loja_salva()
    db = BancoFalso(loja)

    resultado = service.atualizar_perfil(db, loja.id, LojaPerfilUpdate(nome="Pizzaria Nova"))

    assert resultado is loja
    assert loja.nome == "Pizzaria Nova"
    assert loja.descricao == "A melhor pizza"
    assert foi_salva(loja, db, salvar)


def test_atualizar_perfil_de_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.atualizar_perfil(BancoFalso(None), uuid4(), LojaPerfilUpdate(nome="Nova"))

    assert salvar == []


# ------------------------------------------------------- atualizar_informacoes


def test_atualizar_informacoes_altera_campos_e_endereco_parcial(salvar):
    loja = loja_salva()
    db = BancoFalso(loja)

    service.atualizar_informacoes(
        db,
        loja.id,
        LojaInformacoesUpdate(
            descricao=None,
            taxa_entrega=0,
            endereco={"numero": "200", "uf": "pb"},
        ),
    )

    assert loja.descricao is None
    assert loja.taxa_entrega == 0
    assert loja.categoria == CategoriaLoja.PIZZARIA
    assert (loja.endereco.numero, loja.endereco.uf) == ("200", "PB")
    assert (loja.endereco.bairro, loja.endereco.cidade) == ("Centro", "Garanhuns")
    assert foi_salva(loja, db, salvar)


@pytest.mark.parametrize(
    "atual, alteracao",
    [
        ({}, {"tempo_estimado_max": 20}),  # 30 até 20
        ({}, {"tempo_estimado_min": 60}),  # 60 até 50
        ({"tempo_estimado_min": None, "tempo_estimado_max": None}, {"tempo_estimado_min": 40, "tempo_estimado_max": 10}),
    ],
    ids=["max-novo-menor", "min-novo-maior", "os-dois-novos"],
)
def test_atualizar_informacoes_confere_o_tempo_como_vai_ficar(salvar, atual, alteracao):
    loja = loja_salva(**atual)
    antes = vars(loja).copy()

    with pytest.raises(DadosInvalidos, match=MENSAGEM_TEMPO_ESTIMADO):
        service.atualizar_informacoes(BancoFalso(loja), loja.id, LojaInformacoesUpdate(**alteracao))

    assert vars(loja) == antes
    assert salvar == []


@pytest.mark.parametrize(
    "alteracao",
    [{"tempo_estimado_max": 30}, {"tempo_estimado_min": None}, {"tempo_estimado_max": None}],
    ids=["max-igual-ao-min", "apaga-min", "apaga-max"],
)
def test_atualizar_informacoes_aceita_tempo_coerente(salvar, alteracao):
    loja = loja_salva()

    service.atualizar_informacoes(BancoFalso(loja), loja.id, LojaInformacoesUpdate(**alteracao))

    assert len(salvar) == 1


def test_atualizar_informacoes_de_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.atualizar_informacoes(BancoFalso(None), uuid4(), LojaInformacoesUpdate(taxa_entrega=0))

    assert salvar == []


# --------------------------------------------------------------------- horários


def test_listar_horarios_devolve_os_da_loja():
    loja = loja_salva(horarios=["h1", "h2"])

    assert service.listar_horarios(BancoFalso(loja), loja.id) == ["h1", "h2"]


def test_listar_horarios_de_inexistente_levanta_404():
    with pytest.raises(PerfilNaoEncontrado):
        service.listar_horarios(BancoFalso(None), uuid4())


def test_definir_horarios_substitui_todos(salvar):
    loja = loja_salva(horarios=["antigo-1", "antigo-2"])
    db = BancoFalso(loja)
    dados = HorariosUpdate(
        horarios=[
            {"dia_semana": "SEXTA", "abre": "18:00", "fecha": "23:00"},
            {"dia_semana": "SABADO", "abre": "18:00", "fecha": "02:00"},
        ]
    )

    resultado = service.definir_horarios(db, loja.id, dados)

    assert resultado is loja.horarios
    assert all(isinstance(h, HorarioFuncionamento) for h in resultado)
    assert [(h.dia_semana, h.abre, h.fecha) for h in resultado] == [
        (DiaSemana.SEXTA, time(18), time(23)),
        (DiaSemana.SABADO, time(18), time(2)),
    ]
    # Os antigos são apagados no banco antes de inserir os novos, para não
    # bater na unicidade (loja, dia, abre) quando o mesmo horário é reenviado.
    assert db.eventos == [("flush", [])]
    assert foi_salva(loja, db, salvar)


def test_definir_lista_vazia_apaga_todos(salvar):
    loja = loja_salva(horarios=["antigo"])

    assert service.definir_horarios(BancoFalso(loja), loja.id, HorariosUpdate(horarios=[])) == []
    assert len(salvar) == 1


def test_definir_horarios_de_inexistente_nao_salva(salvar):
    with pytest.raises(PerfilNaoEncontrado):
        service.definir_horarios(BancoFalso(None), uuid4(), HorariosUpdate(horarios=[]))

    assert salvar == []


# ------------------------------------------------- alterar_status_funcionamento


@pytest.mark.parametrize("novo", list(StatusFuncionamento))
def test_loja_ativa_pode_ir_para_qualquer_status(salvar, novo):
    loja = loja_salva()
    db = BancoFalso(loja)

    resultado = service.alterar_status_funcionamento(db, loja.id, novo)

    assert resultado is loja
    assert loja.status_funcionamento == novo
    assert foi_salva(loja, db, salvar)


@pytest.mark.parametrize("conta", [StatusConta.SUSPENSO, StatusConta.PENDENTE_APROVACAO])
def test_loja_nao_ativa_nao_abre(salvar, conta):
    loja = loja_salva(status=conta)

    with pytest.raises(AcaoNaoPermitida, match="conta ativa podem abrir"):
        service.alterar_status_funcionamento(BancoFalso(loja), loja.id, StatusFuncionamento.ABERTO)

    assert loja.status_funcionamento == StatusFuncionamento.FECHADO
    assert salvar == []


@pytest.mark.parametrize("novo", [StatusFuncionamento.FECHADO, StatusFuncionamento.INDISPONIVEL])
def test_loja_suspensa_ainda_pode_fechar(salvar, novo):
    loja = loja_salva(status=StatusConta.SUSPENSO, status_funcionamento=StatusFuncionamento.ABERTO)

    service.alterar_status_funcionamento(BancoFalso(loja), loja.id, novo)

    assert loja.status_funcionamento == novo
    assert len(salvar) == 1


# ------------------------------------------------------------------ remover_loja


@pytest.mark.parametrize("status", [StatusFuncionamento.FECHADO, StatusFuncionamento.INDISPONIVEL])
def test_remover_chama_remover_cadastro_com_mensagem(remocoes, status):
    loja = loja_salva(status_funcionamento=status)
    db = BancoFalso(loja)

    service.remover_loja(db, loja.id)

    assert len(remocoes) == 1
    assert remocoes[0][:2] == (db, loja)
    assert "dados vinculados a esta loja" in remocoes[0][2]


def test_nao_remove_loja_aberta(remocoes):
    loja = loja_salva(status_funcionamento=StatusFuncionamento.ABERTO)

    with pytest.raises(AcaoNaoPermitida, match="Feche a loja antes de apagar a conta"):
        service.remover_loja(BancoFalso(loja), loja.id)

    assert remocoes == []


def test_remover_inexistente_levanta_404(remocoes):
    with pytest.raises(PerfilNaoEncontrado):
        service.remover_loja(BancoFalso(None), uuid4())

    assert remocoes == []
