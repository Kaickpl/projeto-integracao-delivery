import smtplib

from src.core import email


def test_falha_smtp_omite_destinatario_e_conteudo(monkeypatch, caplog):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    segredo = "token-confidencial-de-teste"
    destinatario = "cliente@example.com"

    def smtp_indisponivel(*args, **kwargs):
        raise smtplib.SMTPConnectError(421, f"{destinatario} {segredo}")

    monkeypatch.setattr(email.smtplib, "SMTP", smtp_indisponivel)
    assert not email.enviar_email(destinatario, "Redefinição de senha", segredo)
    assert "SMTPConnectError" in caplog.text
    assert destinatario not in caplog.text
    assert segredo not in caplog.text


def test_falha_no_quit_preserva_envio_aceito(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_SEGURANCA", "nenhuma")
    enviados = []

    class SMTP:
        def send_message(self, msg, to_addrs):
            enviados.append((msg["To"], to_addrs, msg.get_content().strip()))

        def quit(self):
            raise smtplib.SMTPServerDisconnected()

        def close(self):
            pass

    monkeypatch.setattr(email.smtplib, "SMTP", lambda *args, **kwargs: SMTP())
    assert email.enviar_email("destino@example.com", "Assunto", "Mensagem")
    assert enviados == [("destino@example.com", ["destino@example.com"], "Mensagem")]
