"""Envio de emails da API.

Dois jeitos de enviar, escolhidos pelas variáveis de ambiente:

1. SMTP (ex.: Gmail com senha de app; o PythonAnywhere gratuito bloqueia
   SMTP, mas abre exceção para o Gmail): defina SMTP_HOST, SMTP_USERNAME,
   SMTP_PASSWORD e MAIL_FROM; SMTP_PORT assume 587 e SMTP_USE_TLS assume true.
2. API HTTP da Brevo (api.brevo.com está na allowlist do PythonAnywhere
   gratuito): defina BREVO_API_KEY e MAIL_FROM.

Se BREVO_API_KEY estiver definida, ela tem prioridade sobre o SMTP.
"""

import json
import os
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr

from flask import has_request_context, request

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _valor(nome):
    valor = os.getenv(nome)
    return valor.strip() if valor and valor.strip() else None


def email_configurado():
    """True se há configuração suficiente para enviar emails."""
    if not _valor("MAIL_FROM"):
        return False
    if _valor("BREVO_API_KEY"):
        return True
    return all(_valor(nome) for nome in ("SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD"))


def enviar(destinatario, email, reply_to=None):
    """Envia um EmailPronto (app/email_layout.py), com as imagens embutidas."""
    enviar_email(
        destinatario, email.assunto, email.texto, email.html,
        reply_to=reply_to, imagens=email.imagens,
    )


def enviar_email(destinatario, assunto, texto, html=None, reply_to=None, imagens=None):
    """Envia um email. Levanta RuntimeError ou OSError se não conseguir.

    reply_to: endereço que recebe a resposta (ex.: o aluno que pediu suporte).
    imagens: lista de app.email_layout.Imagem citadas no HTML como cid:.
    """
    remetente = _valor("MAIL_FROM")
    if not remetente:
        raise RuntimeError("Configuração de email incompleta; defina: MAIL_FROM")

    if _valor("BREVO_API_KEY"):
        _enviar_pela_brevo(
            remetente, destinatario, assunto, texto,
            _html_com_imagens_hospedadas(html, imagens), reply_to,
        )
    else:
        _enviar_por_smtp(remetente, destinatario, assunto, texto, html, reply_to, imagens)


def _html_com_imagens_hospedadas(html, imagens):
    """Na Brevo as imagens vão por link para /static/email/ desta API."""
    if not html or not imagens:
        return html
    base = request.host_url if has_request_context() else None
    for imagem in imagens:
        if base:
            url = f"{base}static/email/{imagem.arquivo}"
            html = html.replace(f"cid:{imagem.cid}", url)
    return html


def _enviar_pela_brevo(remetente, destinatario, assunto, texto, html, reply_to=None):
    nome, endereco = parseaddr(remetente)
    if not endereco:
        raise RuntimeError("MAIL_FROM não contém um email válido.")
    remetente_brevo = {"email": endereco}
    if nome:
        remetente_brevo["name"] = nome

    corpo = {
        "sender": remetente_brevo,
        "to": [{"email": destinatario}],
        "subject": assunto,
        "textContent": texto,
    }
    if html:
        corpo["htmlContent"] = html
    if reply_to:
        corpo["replyTo"] = {"email": reply_to}

    requisicao = urllib.request.Request(
        BREVO_URL,
        data=json.dumps(corpo).encode("utf-8"),
        headers={
            "api-key": _valor("BREVO_API_KEY"),
            "accept": "application/json",
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(requisicao, timeout=10) as resposta:
            if resposta.status >= 300:
                raise RuntimeError(f"Brevo respondeu {resposta.status}.")
    except urllib.error.HTTPError as erro:
        detalhe = erro.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Brevo respondeu {erro.code}: {detalhe}") from erro


def _enviar_por_smtp(remetente, destinatario, assunto, texto, html, reply_to=None, imagens=None):
    configuracao = {
        "SMTP_HOST": _valor("SMTP_HOST"),
        "SMTP_USERNAME": _valor("SMTP_USERNAME"),
        "SMTP_PASSWORD": _valor("SMTP_PASSWORD"),
    }
    ausentes = [nome for nome, valor in configuracao.items() if not valor]
    if ausentes:
        raise RuntimeError(
            "Configuração de email incompleta; defina BREVO_API_KEY ou: "
            + ", ".join(sorted(ausentes))
        )

    try:
        porta = int(os.getenv("SMTP_PORT", "587"))
    except ValueError as erro:
        raise RuntimeError("SMTP_PORT deve ser um inteiro válido.") from erro
    if not 1 <= porta <= 65535:
        raise RuntimeError("SMTP_PORT deve estar entre 1 e 65535.")

    tls_config = os.getenv("SMTP_USE_TLS", "true").strip().lower()
    if tls_config not in {"true", "1", "yes", "on", "false", "0", "no", "off"}:
        raise RuntimeError("SMTP_USE_TLS deve ser um valor booleano.")
    usar_tls = tls_config in {"true", "1", "yes", "on"}

    mensagem = EmailMessage()
    mensagem["Subject"] = assunto
    mensagem["From"] = remetente
    mensagem["To"] = destinatario
    if reply_to:
        mensagem["Reply-To"] = reply_to
    mensagem.set_content(texto)
    if html:
        mensagem.add_alternative(html, subtype="html")
        if imagens:
            parte_html = mensagem.get_payload()[1]
            for imagem in imagens:
                parte_html.add_related(
                    imagem.conteudo(), "image", imagem.tipo,
                    cid=f"<{imagem.cid}>", filename=imagem.arquivo,
                    disposition="inline",
                )

    with smtplib.SMTP(configuracao["SMTP_HOST"], porta, timeout=10) as servidor:
        if usar_tls:
            servidor.starttls(context=ssl.create_default_context())
        servidor.login(configuracao["SMTP_USERNAME"], configuracao["SMTP_PASSWORD"])
        servidor.send_message(mensagem)
