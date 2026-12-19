"""
Cache em Redis tolerante a falhas (Render Free).

``RedisCacheTolerante`` é o ``django.core.cache.backends.redis.RedisCache``
do Django com uma regra a mais: se o Redis não responder (fora do ar,
reiniciando, rede), a operação não derruba a requisição. Ela se comporta
como cache vazio e registra um aviso no log (no máximo um por minuto por
processo, para não inundar o log durante a queda):

- leitura (``get``, ``get_many``, ``has_key``) → valor padrão / vazio;
- escrita (``set``, ``set_many``, ``touch``, ``delete``…) → ignorada;
- ``add`` → True: limites de tentativas e travas "deixam passar" (falha
  aberta). Sem o Redis o portal continua funcionando; a proteção volta
  junto com ele;
- ``incr`` → o próprio incremento (como se a chave fosse nova).

Também desliga as novas tentativas automáticas do cliente redis-py: com o
Redis fora, cada operação espera só o tempo de socket configurado
(``gestao_contrato.cache_config``) uma vez.
"""
import logging
import time

from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.redis import RedisCache

logger = logging.getLogger(__name__)

# Intervalo mínimo (s) entre dois avisos de Redis indisponível no log.
INTERVALO_AVISO = 60
_ultimo_aviso = [0.0]


def _erros_redis():
    try:
        from redis.exceptions import RedisError
    except ImportError:  # pragma: no cover — redis está no requirements
        return (OSError,)
    return (RedisError, OSError)


ERROS_REDIS = _erros_redis()


def _avisar(operacao, exc):
    agora = time.monotonic()
    if agora - _ultimo_aviso[0] >= INTERVALO_AVISO:
        _ultimo_aviso[0] = agora
        logger.warning(
            'Cache Redis indisponível (%s: %s). Seguindo sem cache; limites de '
            'tentativas e travas do portal liberados até o Redis voltar.',
            operacao, exc,
        )


class RedisCacheTolerante(RedisCache):
    """RedisCache do Django que trata a queda do Redis como cache vazio."""

    def __init__(self, server, params):
        params = dict(params)
        opcoes = dict(params.get('OPTIONS') or {})
        if 'retry' not in opcoes:
            try:
                from redis.backoff import NoBackoff
                from redis.retry import Retry
                opcoes['retry'] = Retry(NoBackoff(), 0)
            except ImportError:  # pragma: no cover
                pass
        params['OPTIONS'] = opcoes
        super().__init__(server, params)

    def get(self, key, default=None, version=None):
        try:
            return super().get(key, default, version)
        except ERROS_REDIS as e:
            _avisar('get', e)
            return default

    def get_many(self, keys, version=None):
        try:
            return super().get_many(keys, version)
        except ERROS_REDIS as e:
            _avisar('get_many', e)
            return {}

    def has_key(self, key, version=None):
        try:
            return super().has_key(key, version)
        except ERROS_REDIS as e:
            _avisar('has_key', e)
            return False

    def add(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        try:
            return super().add(key, value, timeout, version)
        except ERROS_REDIS as e:
            _avisar('add', e)
            return True  # falha aberta: limites e travas deixam passar

    def set(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        try:
            return super().set(key, value, timeout, version)
        except ERROS_REDIS as e:
            _avisar('set', e)
            return None

    def set_many(self, data, timeout=DEFAULT_TIMEOUT, version=None):
        try:
            return super().set_many(data, timeout, version)
        except ERROS_REDIS as e:
            _avisar('set_many', e)
            return list(data)

    def touch(self, key, timeout=DEFAULT_TIMEOUT, version=None):
        try:
            return super().touch(key, timeout, version)
        except ERROS_REDIS as e:
            _avisar('touch', e)
            return False

    def delete(self, key, version=None):
        try:
            return super().delete(key, version)
        except ERROS_REDIS as e:
            _avisar('delete', e)
            return False

    def delete_many(self, keys, version=None):
        try:
            return super().delete_many(keys, version)
        except ERROS_REDIS as e:
            _avisar('delete_many', e)
            return None

    def incr(self, key, delta=1, version=None):
        try:
            return super().incr(key, delta, version)
        except ERROS_REDIS as e:
            _avisar('incr', e)
            return delta

    def clear(self):
        try:
            return super().clear()
        except ERROS_REDIS as e:
            _avisar('clear', e)
            return False
