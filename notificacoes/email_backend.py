"""
Backend de e-mail que aplica o modo de teste a todo e-mail do sistema.

É o ``EMAIL_BACKEND`` do projeto e repassa as mensagens ao backend real
(``EMAIL_BACKEND_REAL``: SMTP, console etc.). Assim, mesmo os envios que não
passam por ``notificacoes.services`` (``send_mail`` do portal, relatórios,
avisos internos) respeitam o modo de teste:

- ``TEST_MODE=False``: repassa a mensagem sem mudança;
- ``TEST_MODE=True`` com ``TEST_RECIPIENT_EMAIL``: troca todos os
  destinatários (to/cc/bcc) pelo destinatário de teste;
- ``TEST_MODE=True`` sem ``TEST_RECIPIENT_EMAIL``: a mensagem não é enviada
  e o bloqueio é registrado no log.
"""
import logging

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend

from .modo_teste import (
    CANAL_EMAIL, destinatario_teste, mascarar_email, modo_teste_ativo,
)

logger = logging.getLogger('notificacoes.modo_teste')

CABECALHO_ORIGINAL = 'X-Modo-Teste-Destinatario-Original'
_BACKEND_PADRAO = 'django.core.mail.backends.smtp.EmailBackend'


class ModoTesteEmailBackend(BaseEmailBackend):

    def __init__(self, fail_silently=False, backend_real=None, **kwargs):
        super().__init__(fail_silently=fail_silently)
        caminho = backend_real or getattr(settings, 'EMAIL_BACKEND_REAL', '') or _BACKEND_PADRAO
        if caminho == f'{__name__}.{type(self).__name__}':
            caminho = _BACKEND_PADRAO  # evita recursão se configurado errado
        self.backend_real = get_connection(caminho, fail_silently=fail_silently, **kwargs)

    def open(self):
        return self.backend_real.open()

    def close(self):
        return self.backend_real.close()

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not modo_teste_ativo():
            return self.backend_real.send_messages(email_messages)

        destino = destinatario_teste(CANAL_EMAIL)
        liberadas = []
        for msg in email_messages:
            originais = list(msg.to or []) + list(msg.cc or []) + list(msg.bcc or [])
            mascarados = ', '.join(mascarar_email(e) for e in originais) or '(nenhum)'
            if not destino:
                logger.warning(
                    '[TEST_MODE] e-mail bloqueado (sem TEST_RECIPIENT_EMAIL): '
                    'assunto=%r original=%s', msg.subject, mascarados,
                )
                continue
            if originais != [destino]:
                logger.warning(
                    '[TEST_MODE] e-mail redirecionado: original=%s → efetivo=%s',
                    mascarados, destino,
                )
                msg.extra_headers = {
                    k: v for k, v in (msg.extra_headers or {}).items()
                    if k.lower() not in ('to', 'cc', 'bcc')
                }
                msg.extra_headers.setdefault(CABECALHO_ORIGINAL, mascarados)
            msg.to = [destino]
            msg.cc = []
            msg.bcc = []
            liberadas.append(msg)

        if not liberadas:
            return 0
        return self.backend_real.send_messages(liberadas)
