"""
Modo de teste das notificações (decisão D01).

Com ``TEST_MODE=True`` nenhuma mensagem vai para o destinatário real:

- e-mail vai só para ``TEST_RECIPIENT_EMAIL``;
- SMS e WhatsApp vão só para ``TEST_RECIPIENT_PHONE``;
- sem o destinatário de teste do canal, o envio é bloqueado
  (``EnvioBloqueadoModoTeste``) e registrado como bloqueado.

O destinatário real nunca é usado como alternativa em modo de teste.
Nos logs, o destinatário original aparece mascarado (``jo***@dominio.com``,
``(31) 9****-1234``).

O valor vem do ambiente (``.env``). Na falta da variável, ``TEST_MODE`` vale
``True`` (o padrão seguro): produção precisa de ``TEST_MODE=False`` explícito.
"""
import logging
import re

from django.conf import settings

logger = logging.getLogger('notificacoes.modo_teste')

CANAL_EMAIL = 'EMAIL'
CANAL_SMS = 'SMS'
CANAL_WHATSAPP = 'WHATSAPP'

_NOME_CANAL = {
    CANAL_EMAIL: 'e-mail',
    CANAL_SMS: 'SMS',
    CANAL_WHATSAPP: 'WhatsApp',
}

_VARIAVEL_CANAL = {
    CANAL_EMAIL: 'TEST_RECIPIENT_EMAIL',
    CANAL_SMS: 'TEST_RECIPIENT_PHONE',
    CANAL_WHATSAPP: 'TEST_RECIPIENT_PHONE',
}


class EnvioBloqueadoModoTeste(Exception):
    """Envio bloqueado: modo de teste ativo sem destinatário de teste do canal."""

    def __init__(self, canal, destinatario_original=''):
        self.canal = canal
        self.destinatario_mascarado = mascarar_destinatario(canal, destinatario_original)
        super().__init__(
            f'Envio bloqueado: o modo de teste está ativo e não há destinatário '
            f'de teste para {_NOME_CANAL.get(canal, canal)} '
            f'({_VARIAVEL_CANAL.get(canal, "?")} vazio). '
            f'Destinatário original: {self.destinatario_mascarado}.'
        )


# =============================================================================
# Configuração
# =============================================================================

def modo_teste_ativo() -> bool:
    """True quando o modo de teste está ligado (``settings.TEST_MODE``)."""
    return bool(getattr(settings, 'TEST_MODE', True))


def destinatario_teste(canal) -> str:
    """Destinatário de teste configurado para o canal ('' se não houver)."""
    if canal == CANAL_EMAIL:
        valor = getattr(settings, 'TEST_RECIPIENT_EMAIL', '')
    else:
        valor = getattr(settings, 'TEST_RECIPIENT_PHONE', '')
    return (valor or '').strip()


def _canal_de(tipo) -> str:
    """Normaliza o tipo de notificação (TipoNotificacao ou str) para o canal."""
    valor = str(getattr(tipo, 'value', tipo) or '').upper()
    if valor in (CANAL_SMS, CANAL_WHATSAPP):
        return valor
    return CANAL_EMAIL


# =============================================================================
# Mascaramento
# =============================================================================

def mascarar_email(email) -> str:
    """``joao.silva@dominio.com`` → ``jo***@dominio.com``."""
    email = (email or '').strip()
    if '@' not in email:
        return '***' if email else ''
    local, dominio = email.rsplit('@', 1)
    visivel = local[:2] if len(local) > 2 else local[:1]
    return f'{visivel}***@{dominio}'


def mascarar_telefone(telefone) -> str:
    """``+55 31 99876-1234`` → ``(31) 9****-1234``; fixo → ``(31) ****-1234``."""
    bruto = re.sub(r'^whatsapp:', '', (telefone or '').strip(), flags=re.IGNORECASE)
    digitos = re.sub(r'\D', '', bruto)
    if not digitos:
        return ''
    if len(digitos) in (12, 13) and digitos.startswith('55'):
        digitos = digitos[2:]
    if len(digitos) == 11:
        return f'({digitos[:2]}) {digitos[2]}****-{digitos[-4:]}'
    if len(digitos) == 10:
        return f'({digitos[:2]}) ****-{digitos[-4:]}'
    if len(digitos) > 4:
        return f'***{digitos[-4:]}'
    return '***'


def mascarar_destinatario(canal, destinatario) -> str:
    """Mascara conforme o canal."""
    if _canal_de(canal) == CANAL_EMAIL:
        return mascarar_email(destinatario)
    return mascarar_telefone(destinatario)


# =============================================================================
# Resolução do destino efetivo
# =============================================================================

def resolver_destino(canal, destinatario_real) -> str:
    """
    Destino efetivo de um envio.

    - Modo de teste desligado: o próprio destinatário real.
    - Modo de teste ligado: o destinatário de teste do canal. Sem ele, levanta
      ``EnvioBloqueadoModoTeste`` — nunca devolve o destinatário real.
    """
    canal = _canal_de(canal)
    if not modo_teste_ativo():
        return destinatario_real

    destino = destinatario_teste(canal)
    if not destino:
        erro = EnvioBloqueadoModoTeste(canal, destinatario_real)
        logger.warning(
            '[TEST_MODE] %s bloqueado (sem %s): original=%s',
            _NOME_CANAL[canal], _VARIAVEL_CANAL[canal], erro.destinatario_mascarado,
        )
        raise erro

    logger.warning(
        '[TEST_MODE] %s redirecionado: original=%s → efetivo=%s',
        _NOME_CANAL[canal], mascarar_destinatario(canal, destinatario_real), destino,
    )
    return destino


def destino_para_registro(canal, destinatario_real):
    """
    ``(modo_teste, destino_efetivo)`` para gravar na auditoria do envio,
    sem levantar exceção nem gerar log.
    """
    canal = _canal_de(canal)
    if not modo_teste_ativo():
        return False, destinatario_real or ''
    return True, destinatario_teste(canal)


def contexto_faixa() -> dict:
    """Dados da faixa de aviso exibida nas telas internas."""
    if not modo_teste_ativo():
        return {'modo_teste_ativo': False}
    email = destinatario_teste(CANAL_EMAIL)
    telefone = destinatario_teste(CANAL_SMS)
    return {
        'modo_teste_ativo': True,
        'modo_teste_email': mascarar_email(email),
        'modo_teste_telefone': mascarar_telefone(telefone),
    }
