"""
Verificações de sistema do app core (`manage.py check --deploy`).

D01: TEST_MODE vem do ambiente e, sem a variável, vale True (nada vai ao
destinatário real). Em produção isso silencia as notificações — por isso o
deploy precisa declarar TEST_MODE explicitamente. Estas verificações só rodam
com `--deploy`; a inicialização normal não é afetada.
"""
import os

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


def _test_mode_definido_no_ambiente():
    """True se TEST_MODE foi informado no ambiente ou no .env (python-decouple)."""
    if 'TEST_MODE' in os.environ:
        return True
    try:
        from decouple import config
        return config('TEST_MODE', default=None) is not None
    except Exception:
        return False


@register(Tags.security, deploy=True)
def verificar_test_mode(app_configs=None, **kwargs):
    if settings.DEBUG:
        return []
    erros = []
    if not _test_mode_definido_no_ambiente():
        erros.append(Error(
            'TEST_MODE não está definido no ambiente com DEBUG=False.',
            hint='Defina TEST_MODE explicitamente (False em produção, True em '
                 'homologação). Sem a variável vale True e nenhuma notificação '
                 'chega ao destinatário real (D01).',
            id='core.E001',
        ))
    if getattr(settings, 'TEST_MODE', True):
        erros.append(Warning(
            'TEST_MODE está ativo com DEBUG=False: as notificações vão só ao '
            'destinatário de teste.',
            hint='Em produção use TEST_MODE=False.',
            id='core.W001',
        ))
    return erros
