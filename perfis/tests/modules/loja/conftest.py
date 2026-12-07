from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.database import get_db
from src.core.erros import registrar_tratamento_de_erros
from src.core.permissoes import UsuarioAutenticado, usuario_autenticado
from src.modules.loja import router, service

PERMISSOES_LOJA = frozenset(
    {
        "perfil:ler_proprio",
        "perfil:editar_proprio",
        "perfil:remover_proprio",
        "loja:operar",
    }
)
PERMISSOES_ADMIN = frozenset(
    {
        "perfis:listar",
        "perfis:editar_qualquer",
        "perfis:alterar_status",
        "perfis:remover_qualquer",
        "admins:criar",
        "entregadores:listar",
    }
)

CNPJ_VALIDO = "11222333000181"


class BancoFalso:
    pass


def usuario_com(
    *permissoes: str, conta_id: UUID | None = None, role: str = "LOJA"
) -> UsuarioAutenticado:
    return UsuarioAutenticado(
        conta_id=conta_id or uuid4(),
        role=role,
        permissoes=frozenset(permissoes),
    )


def admin() -> UsuarioAutenticado:
    return usuario_com(*PERMISSOES_ADMIN, role="ADMIN")


class ServicoFalso:
    """Substitui uma função do service e guarda como ela foi chamada."""

    def __init__(self, retorno=None, erro=None):
        self.retorno = retorno
        self.erro = erro
        self.chamadas = []

    def __call__(self, *args, **kwargs):
        self.chamadas.append((args, kwargs))
        if self.erro:
            raise self.erro
        return self.retorno


@pytest.fixture
def instalar(monkeypatch):
    def _instalar(nome, retorno=None, erro=None):
        falso = ServicoFalso(retorno, erro)
        monkeypatch.setattr(service, nome, falso)
        return falso

    return _instalar


@pytest.fixture
def conta_id():
    """Conta da loja logada nos testes de rota."""
    return uuid4()


@pytest.fixture
def app(conta_id):
    app = FastAPI()
    app.include_router(router.router)
    # Mesmo formato de erro do main.py: {"erro": true, "mensagem": "..."}.
    registrar_tratamento_de_erros(app)
    app.dependency_overrides[get_db] = lambda: BancoFalso()
    # Usuário logado: dono de `conta_id`, com as permissões do papel LOJA.
    app.dependency_overrides[usuario_autenticado] = lambda: usuario_com(
        *PERMISSOES_LOJA, conta_id=conta_id
    )
    return app


@pytest.fixture
def client(app):
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def endereco_payload():
    """Compatível com EnderecoCreate (CEP com hífen e UF minúscula de propósito)."""
    return {
        "cep": "55290-000",
        "logradouro": "Rua das Flores",
        "numero": "100",
        "complemento": None,
        "bairro": "Centro",
        "cidade": "Garanhuns",
        "uf": "pe",
        "referencia": None,
    }


@pytest.fixture
def loja_payload(conta_id):
    """Compatível com LojaResponse."""
    return {
        "id": str(conta_id),
        "nome": "Pizzaria do Zé",
        "cpf_cnpj": CNPJ_VALIDO,
        "email": "contato@pizzariadoze.com",
        "telefone": "8737610000",
        "status": "ATIVO",
        "razao_social": "Zé Pizzas LTDA",
        "descricao": "A melhor pizza da cidade",
        "url_imagem": "https://img.exemplo.com/ze.png",
        "categoria": "PIZZARIA",
        "taxa_entrega": 590,
        "tempo_estimado_min": 30,
        "tempo_estimado_max": 50,
        "status_funcionamento": "FECHADO",
        "endereco": {
            "cep": "55290000",
            "logradouro": "Rua das Flores",
            "numero": "100",
            "complemento": None,
            "bairro": "Centro",
            "cidade": "Garanhuns",
            "uf": "PE",
            "referencia": None,
        },
        "criado_em": "2026-01-01T12:00:00Z",
        "atualizado_em": "2026-01-01T12:00:00Z",
    }


@pytest.fixture
def loja_create_payload(endereco_payload):
    """Corpo válido para LojaCreate (CNPJ com pontuação de propósito)."""
    return {
        "nome": "Pizzaria do Zé",
        "cpf_cnpj": "11.222.333/0001-81",
        "email": "contato@pizzariadoze.com",
        "senha": "senha123",
        "telefone": "8737610000",
        "razao_social": "Zé Pizzas LTDA",
        "endereco": endereco_payload,
    }


@pytest.fixture
def horarios_payload():
    """Almoço e jantar na sexta; sábado passa da meia-noite."""
    return [
        {"dia_semana": "SEXTA", "abre": "11:00:00", "fecha": "14:00:00"},
        {"dia_semana": "SEXTA", "abre": "18:00:00", "fecha": "23:00:00"},
        {"dia_semana": "SABADO", "abre": "18:00:00", "fecha": "02:00:00"},
    ]
