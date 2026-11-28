"""Envio de e-mails transacionais por SMTP."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from src.core.config import Settings

logger = logging.getLogger(__name__)
TIMEOUT_SMTP_SEGUNDOS = 10


def enviar_email(destinatario: str, assunto: str, texto: str, html: str | None = None) -> bool:
    """Envia um e-mail e devolve se o servidor SMTP aceitou.

    Os registros de erro não levam destinatário nem conteúdo, porque os e-mails
    deste serviço carregam links de uso único.
    """
    config = Settings()
    if not config.SMTP_HOST:
        logger.warning("SMTP_HOST não configurado: o e-mail '%s' não foi enviado", assunto)
        return False

    mensagem = EmailMessage()
    mensagem["Subject"] = assunto
    mensagem["From"] = config.SMTP_REMETENTE
    mensagem["To"] = destinatario
    mensagem.set_content(texto)
    if html:
        mensagem.add_alternative(html, subtype="html")

    try:
        if config.SMTP_SEGURANCA == "ssl":
            conexao = smtplib.SMTP_SSL(
                config.SMTP_HOST,
                config.SMTP_PORT,
                timeout=TIMEOUT_SMTP_SEGUNDOS,
                context=ssl.create_default_context(),
            )
        else:
            conexao = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=TIMEOUT_SMTP_SEGUNDOS)
        with conexao as smtp:
            if config.SMTP_SEGURANCA == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            if config.SMTP_USUARIO:
                smtp.login(config.SMTP_USUARIO, config.SMTP_SENHA.get_secret_value())
            smtp.send_message(mensagem)
    except (OSError, smtplib.SMTPException) as erro:
        logger.error("Falha ao enviar o e-mail '%s': %s", assunto, type(erro).__name__)
        return False
    return True
