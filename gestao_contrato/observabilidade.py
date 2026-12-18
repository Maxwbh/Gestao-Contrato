"""
Configuração do Sentry sem dados pessoais.

- ``send_default_pii=False``: o Sentry não recebe usuário, IP, cookies nem
  cabeçalhos de autenticação.
- O filtro padrão do Sentry só reconhece nomes em inglês (``password`` etc.);
  a lista abaixo acrescenta os nomes usados nos formulários do sistema
  (``senha``, ``nova_senha``, ``cpf``...), para que nunca saiam em texto.

Funciona sem o pacote ``sentry_sdk`` instalado: nada é configurado.
"""

# Chaves (variáveis locais, campos de formulário, cabeçalhos, cookies) cujo
# valor é sempre substituído pelo Sentry antes do envio.
SENTRY_DENYLIST_EXTRA = [
    'senha', 'senha_atual', 'nova_senha', 'confirmar_senha',
    'password', 'password1', 'password2', 'old_password',
    'new_password1', 'new_password2',
    'token', 'codigo', 'cpf', 'cnpj', 'documento',
]


def opcoes_sentry(dsn, scrubber_cls=None, denylist_padrao=()):
    """Argumentos de ``sentry_sdk.init`` (sem importar o SDK)."""
    opcoes = {
        'dsn': dsn,
        'traces_sample_rate': 1.0,
        'send_default_pii': False,
    }
    if scrubber_cls is not None:
        denylist = list(dict.fromkeys([*denylist_padrao, *SENTRY_DENYLIST_EXTRA]))
        opcoes['event_scrubber'] = scrubber_cls(denylist=denylist)
    return opcoes


def iniciar_sentry(dsn):
    """Inicia o Sentry se o DSN e o pacote existirem. Devolve True se iniciou."""
    if not dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
    except ImportError:
        return False
    try:
        from sentry_sdk.scrubber import EventScrubber, DEFAULT_DENYLIST
    except ImportError:  # SDK antigo, sem EventScrubber
        EventScrubber, DEFAULT_DENYLIST = None, ()
    sentry_sdk.init(
        integrations=[DjangoIntegration()],
        **opcoes_sentry(dsn, EventScrubber, DEFAULT_DENYLIST),
    )
    return True
