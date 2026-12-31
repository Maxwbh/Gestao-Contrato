"""
Campo de modelo para segredos em repouso (senha SMTP, tokens de WhatsApp).

Grava o valor cifrado (Fernet, core.crypto) e devolve o texto claro ao ler, de
modo que o código que usa o segredo (envio de e-mail, chamadas ao provedor)
continua igual. Por isso:
  • não dá para filtrar por ele no banco (cada cifra sai diferente);
  • valor legado ainda em texto claro é lido como está e passa a ser cifrado no
    próximo save (a migração de dados cifra todos de uma vez);
  • no formulário, vira campo de senha que nunca devolve o valor ao navegador.
"""
from django import forms
from django.db import models

from core.crypto import decrypt_str, encrypt_str

# Todo token Fernet começa com a versão 0x80 em base64 urlsafe.
_PREFIXO_FERNET = 'gAAAAA'


def eh_cifrado(valor) -> bool:
    """True se `valor` é um token Fernet que decifra com a chave atual."""
    return (isinstance(valor, str) and valor.startswith(_PREFIXO_FERNET)
            and decrypt_str(valor) != '')


class SegredoCifradoField(models.TextField):
    """TextField que cifra ao gravar e decifra ao ler."""

    description = 'Segredo cifrado (Fernet)'

    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        if value.startswith(_PREFIXO_FERNET):
            claro = decrypt_str(value)
            return claro if claro else ''
        return value  # legado em texto claro

    def to_python(self, value):
        if value is None or isinstance(value, str):
            return value
        return str(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value or eh_cifrado(value):
            return value
        return encrypt_str(value)

    def formfield(self, **kwargs):
        # TextField sugere Textarea (e o admin, o dele); o segredo é sempre um
        # campo de senha que não devolve o valor ao navegador.
        if not isinstance(kwargs.get('widget'), forms.PasswordInput):
            kwargs['widget'] = forms.PasswordInput(render_value=False,
                                                   attrs={'autocomplete': 'new-password'})
        return super().formfield(**kwargs)
