"""Aceite local no navegador com Auth, Perfis, RBAC e Mailpit reais."""
import os
import re
import time
import uuid
from urllib.parse import urlsplit

import httpx
import pytest

from tests.test_integracao_servicos import _ambiente_integracao, _cpf_valido, _validar_no_rbac

FRONTEND = "http://localhost:3000"
MAILPIT = "http://127.0.0.1:18025"


def _link_recebido(client, email):
    limite = time.monotonic() + 10
    while time.monotonic() < limite:
        busca = client.get(f"{MAILPIT}/api/v1/search", params={"query": f"to:{email}"})
        busca.raise_for_status()
        mensagens = busca.json()["messages"] or []
        if mensagens:
            detalhes = client.get(f"{MAILPIT}/api/v1/message/{mensagens[0]['ID']}")
            detalhes.raise_for_status()
            mensagem = detalhes.json()
            assert [destino["Address"] for destino in mensagem["To"]] == [email]
            link = re.search(r"http://localhost:3000/redefinir-senha#token=[A-Za-z0-9_-]{43}", mensagem["Text"])
            if link:
                return link.group(0)
            pytest.fail("Mensagem de recuperação recebida sem link válido")
        time.sleep(0.2)
    pytest.fail("A mensagem de recuperação não chegou à caixa local")


def test_recuperacao_pelo_email_e_novo_login_no_navegador():
    if os.getenv("RUN_PASSWORD_RECOVERY_BROWSER") != "1":
        pytest.skip("Defina RUN_PASSWORD_RECOVERY_BROWSER=1 para usar o navegador e o Mailpit locais")
    bases = _ambiente_integracao()
    from playwright.sync_api import sync_playwright
    email = f"recuperacao-{uuid.uuid4().hex}@example.com"
    senha, nova_senha = "Senha-inicial-1", "Senha-redefinida-2"

    with httpx.Client(timeout=10) as client, sync_playwright() as pw:
        cadastro = client.post(
            f"{bases['PERFIS']}/clientes",
            headers={"Idempotency-Key": str(uuid.uuid4())},
            json={
                "nome": "Cliente de recuperação",
                "cpf": _cpf_valido(),
                "data_nascimento": "1995-08-20",
                "email": email,
                "senha": senha,
                "telefone": "71999990000",
            },
        )
        assert cadastro.status_code == 201
        assert cadastro.json()["status"] == "ATIVO"

        navegador = pw.chromium.launch(executable_path=os.getenv("INTEGRATION_CHROME_PATH"))
        try:
            contexto = navegador.new_context()
            pagina = contexto.new_page()
            pagina.set_default_timeout(10_000)

            def abrir_login():
                pagina.get_by_role("button", name="Continuar para entrar").click()
                pagina.get_by_label("E-mail", exact=True).fill(email)

            def enviar_senha(valor):
                pagina.get_by_label("Senha", exact=True).fill(valor)
                with pagina.expect_response(
                    lambda resposta: urlsplit(resposta.url).path == "/v1/oauth/entrar",
                ) as login:
                    pagina.get_by_role("button", name="Entrar com sua conta", exact=True).click()
                return login.value.status

            pagina.goto(f"{FRONTEND}/entrar")
            abrir_login()
            assert enviar_senha(senha) == 303
            pagina.wait_for_url("**/conta")
            sessao = pagina.evaluate("JSON.parse(localStorage.getItem('identidade.sessao'))")
            assert sessao["accessToken"] and sessao["refreshToken"]
            assert any(c["name"] == "identidade_sso" for c in contexto.cookies())

            pagina.goto(f"{FRONTEND}/esqueci-senha")
            pagina.get_by_label("E-mail").fill(email)
            with pagina.expect_response("**/v1/senha/esqueci") as pedido:
                pagina.get_by_role("button", name="Pedir link").click()
            assert pedido.value.status == 202
            assert set(pedido.value.json()) == {"mensagem"}
            pagina.get_by_role("heading", name="Confira seu e-mail").wait_for()

            link = _link_recebido(client, email)
            pagina.goto(link)
            pagina.get_by_role("heading", name="Nova senha").wait_for()
            assert not urlsplit(pagina.url).fragment
            pagina.get_by_label("Nova senha", exact=True).fill(nova_senha)
            pagina.get_by_label("Confirme a nova senha").fill(nova_senha)
            with pagina.expect_response("**/v1/senha/redefinir") as redefinicao:
                pagina.get_by_role("button", name="Salvar nova senha").click()
            assert redefinicao.value.status == 204
            pagina.get_by_text("Senha redefinida. Entre com a nova senha.").wait_for()

            assert _validar_no_rbac(client, bases["RBAC"], sessao["accessToken"]).status_code == 401
            refresh = client.post(
                f"{bases['AUTH_REPLICA']}/v1/oauth/tokens",
                data={"grant_type": "refresh_token", "refresh_token": sessao["refreshToken"]},
            )
            assert refresh.status_code == 401

            # O navegador ainda apresenta o cookie antigo. O Auth deve pedir a senha.
            abrir_login()
            assert enviar_senha(senha) == 401
            pagina.goto(f"{FRONTEND}/entrar")
            abrir_login()
            assert enviar_senha(nova_senha) == 303
            pagina.wait_for_url("**/conta")
            assert pagina.evaluate("JSON.parse(localStorage.getItem('identidade.sessao')).accessToken")
        finally:
            navegador.close()
