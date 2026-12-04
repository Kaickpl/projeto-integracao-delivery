"""Envio de e-mails transacionais por SMTP."""
import logging
import smtplib
import ssl
from contextlib import suppress
from email.message import EmailMessage

from src.core.config import Settings

logger = logging.getLogger(__name__)
TIMEOUT_SMTP_SEGUNDOS = 10


def enviar_email(destinatario: str, assunto: str, texto: str) -> bool:
    """Envia um e-mail e devolve se o servidor SMTP aceitou.

    Os registros de erro não levam destinatário nem conteúdo, porque os e-mails
    deste serviço carregam links de uso único.
    """
    config = Settings()
    if not config.SMTP_HOST:
        logger.warning("SMTP_HOST não configurado: o e-mail '%s' não foi enviado", assunto)
        return False

    try:
        mensagem = EmailMessage()
        mensagem["Subject"] = assunto
        mensagem["From"] = config.SMTP_REMETENTE
        mensagem["To"] = destinatario
        mensagem.set_content(texto)

        if config.SMTP_SEGURANCA == "ssl":
            conexao = smtplib.SMTP_SSL(
                config.SMTP_HOST,
                config.SMTP_PORT,
                timeout=TIMEOUT_SMTP_SEGUNDOS,
                context=ssl.create_default_context(),
            )
        else:
            conexao = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=TIMEOUT_SMTP_SEGUNDOS)
        try:
            if config.SMTP_SEGURANCA == "starttls":
                conexao.starttls(context=ssl.create_default_context())
            if config.SMTP_USUARIO:
                conexao.login(config.SMTP_USUARIO, config.SMTP_SENHA.get_secret_value())
            conexao.send_message(mensagem, to_addrs=[destinatario])
        finally:
            # Uma falha em QUIT ocorre depois do aceite de DATA.
            with suppress(OSError, smtplib.SMTPException):
                conexao.quit()
            with suppress(OSError):
                conexao.close()
    except (OSError, smtplib.SMTPException, ValueError) as erro:
        logger.error("Falha ao enviar o e-mail '%s': %s", assunto, type(erro).__name__)
        return False
    return True
