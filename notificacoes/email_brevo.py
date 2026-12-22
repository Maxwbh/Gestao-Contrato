"""
Backend de e-mail do Django que envia pela API HTTPS do Brevo.

Motivo: no plano gratuito do Render as portas de SMTP (25, 465 e 587) ficam
bloqueadas para conexões de saída; a API do Brevo usa HTTPS (porta 443).

Uso (parâmetro ``EMAIL_BACKEND`` no Admin ou no ambiente)::

    EMAIL_BACKEND=notificacoes.email_brevo.BrevoEmailBackend
    BREVO_API_KEY=<chave da API do Brevo>   # só no ambiente; nunca no banco

O backend do modo de teste (``ModoTesteEmailBackend``) continua na frente:
ele troca os destinatários e repassa a mensagem a este backend.

Limitações da API do Brevo:
- cabeçalhos padrão (Message-ID, Return-Path, Errors-To...) não são aceitos e
  são descartados; os cabeçalhos ``X-...`` seguem normalmente. Os bounces
  ficam no painel do Brevo, e não na caixa ``BOUNCE_EMAIL_ADDRESS``;
- a API aceita um só tipo de corpo: com versão HTML, vai o HTML; sem ela,
  vai o texto.
"""
import base64
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

from .modo_teste import mascarar_email

logger = logging.getLogger(__name__)

URL_API = 'https://api.brevo.com/v3/smtp/email'

# Cabeçalhos que a API recusa ou que já vão em campos próprios.
_CABECALHOS_PADRAO = frozenset({
    'message-id', 'return-path', 'errors-to', 'from', 'sender', 'to', 'cc',
    'bcc', 'reply-to', 'subject', 'date', 'mime-version', 'content-type',
    'content-transfer-encoding',
})


class ErroEnvioBrevo(Exception):
    """Falha no envio pela API do Brevo (mensagem sem a chave da API)."""


def _endereco(valor):
    nome, email = parseaddr(str(valor or ''))
    if not email:
        return None
    item = {'email': email}
    if nome:
        item['name'] = nome[:70]
    return item


def _enderecos(valores):
    return [e for e in (_endereco(v) for v in (valores or [])) if e]


def _anexo(anexo):
    """Converte um anexo do Django em ``{name, content(base64)}``."""
    if hasattr(anexo, 'get_payload'):  # MIMEBase
        nome = anexo.get_filename() or 'anexo'
        conteudo = anexo.get_payload(decode=True) or b''
    else:  # EmailAttachment / tupla (filename, content, mimetype)
        nome, conteudo = anexo[0] or 'anexo', anexo[1]
    if isinstance(conteudo, str):
        conteudo = conteudo.encode('utf-8')
    return {'name': nome, 'content': base64.b64encode(conteudo).decode('ascii')}


def montar_payload(mensagem):
    """Corpo JSON da API do Brevo para uma ``EmailMessage`` do Django."""
    remetente = _endereco(mensagem.from_email or settings.DEFAULT_FROM_EMAIL)
    payload = {
        'sender': remetente,
        'to': _enderecos(mensagem.to),
        'subject': mensagem.subject or '',
    }
    cc = _enderecos(mensagem.cc)
    bcc = _enderecos(mensagem.bcc)
    if cc:
        payload['cc'] = cc
    if bcc:
        payload['bcc'] = bcc
    responder = _enderecos(getattr(mensagem, 'reply_to', None))
    if responder:
        payload['replyTo'] = responder[0]

    html = None
    for alternativa in getattr(mensagem, 'alternatives', None) or []:
        conteudo, tipo = alternativa[0], alternativa[1]
        if tipo == 'text/html':
            html = conteudo
            break
    if html is None and getattr(mensagem, 'content_subtype', 'plain') == 'html':
        html = mensagem.body
    if html is not None:
        payload['htmlContent'] = html
    else:
        payload['textContent'] = mensagem.body or ' '

    cabecalhos = {
        k: str(v) for k, v in (mensagem.extra_headers or {}).items()
        if k.lower() not in _CABECALHOS_PADRAO
    }
    if cabecalhos:
        payload['headers'] = cabecalhos

    anexos = [_anexo(a) for a in (mensagem.attachments or [])]
    if anexos:
        payload['attachment'] = anexos
    return payload


class BrevoEmailBackend(BaseEmailBackend):

    def __init__(self, fail_silently=False, api_key=None, timeout=None, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self.api_key = api_key or getattr(settings, 'BREVO_API_KEY', '') or ''
        self.timeout = timeout or getattr(settings, 'EMAIL_TIMEOUT', None) or 10
        self.sessao = None

    def open(self):
        if self.sessao is not None:
            return False
        self.sessao = requests.Session()
        return True

    def close(self):
        if self.sessao is not None:
            self.sessao.close()
            self.sessao = None

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not self.api_key:
            erro = ErroEnvioBrevo(
                'BREVO_API_KEY não configurada: defina a chave no ambiente '
                '(painel do Render) para enviar e-mail pelo Brevo.')
            if self.fail_silently:
                logger.error('[Brevo] %s', erro)
                return 0
            raise erro

        nova = self.open()
        enviados = 0
        try:
            for mensagem in email_messages:
                try:
                    if self._enviar(mensagem):
                        enviados += 1
                except Exception:
                    if not self.fail_silently:
                        raise
                    logger.exception('[Brevo] falha ao enviar e-mail')
        finally:
            if nova:
                self.close()
        return enviados

    def _enviar(self, mensagem):
        payload = montar_payload(mensagem)
        if not payload['to']:
            return False
        try:
            resposta = self.sessao.post(
                URL_API,
                json=payload,
                headers={'api-key': self.api_key, 'accept': 'application/json'},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ErroEnvioBrevo(
                f'Brevo inacessível ({type(exc).__name__}).') from None

        if resposta.status_code in (200, 201, 202):
            try:
                mensagem.brevo_message_id = resposta.json().get('messageId', '')
            except ValueError:
                mensagem.brevo_message_id = ''
            logger.info(
                '[Brevo] e-mail aceito para %s (messageId=%s)',
                ', '.join(mascarar_email(e['email']) for e in payload['to']),
                mensagem.brevo_message_id or '-',
            )
            return True

        try:
            corpo = resposta.json()
            detalhe = f"{corpo.get('code', '')}: {corpo.get('message', '')}".strip(': ')
        except ValueError:
            detalhe = ''
        raise ErroEnvioBrevo(
            f'Brevo recusou o e-mail (HTTP {resposta.status_code})'
            + (f' — {detalhe[:300]}' if detalhe else ''))
