"""
Contadores de tentativas no cache (Redis no Render), usados nos limites de
login e de envio.

Janela fixa de ``janela`` segundos contada da primeira tentativa, com
``cache.add`` + ``cache.incr`` (atômicos no Redis): pedidos simultâneos não
passam do limite. Sem cache, os limites deixam passar (falha aberta) e a
falha fica no log, para o sistema seguir funcionando.
"""
import logging

from django.core.cache import cache

logger = logging.getLogger(__name__)


def _falha_cache(operacao, exc):
    logger.warning('Limites: cache indisponível em %s (%s); limite liberado.', operacao, exc)


def contar(chave, janela):
    """Conta uma tentativa em ``chave`` e devolve o total na janela (0 sem cache)."""
    try:
        if cache.add(chave, 1, timeout=janela):
            return 1
        try:
            return cache.incr(chave)
        except ValueError:  # expirou entre o add e o incr
            cache.set(chave, 1, timeout=janela)
            return 1
    except Exception as e:  # noqa: BLE001 — cache fora do ar não derruba o login
        _falha_cache('contar', e)
        return 0


def total(chave):
    """Tentativas já contadas em ``chave`` (0 sem cache ou sem tentativas)."""
    try:
        return cache.get(chave, 0) or 0
    except Exception as e:  # noqa: BLE001
        _falha_cache('total', e)
        return 0


def zerar(*chaves):
    try:
        cache.delete_many(list(chaves))
    except Exception as e:  # noqa: BLE001
        _falha_cache('zerar', e)
