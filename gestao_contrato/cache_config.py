"""
Escolha do cache do Django (settings.CACHES).

Sem dependência do Django: o settings importa esta função antes de o Django
estar configurado.

- Com ``REDIS_URL`` e fora dos testes: Redis (Key Value do Render Free), com
  prefixo nas chaves e tempos de socket curtos. O backend é o RedisCache do
  próprio Django com uma camada que trata a queda do Redis como "cache vazio"
  (``core.cache.RedisCacheTolerante``): o site continua no ar e os limites de
  tentativas deixam passar (com registro no log) até o Redis voltar.
- Sem ``REDIS_URL`` ou nos testes: LocMem (memória do processo). No Render
  com 2 workers, o LocMem não é compartilhado: cada worker tem os próprios
  contadores e travas — por isso o Redis em produção.
"""

# Tempos (s) de conexão e de leitura no Redis: o Key Value do Render fica na
# mesma rede privada e responde em milissegundos; com ele fora do ar, cada
# operação desiste rápido em vez de prender o worker.
REDIS_SOCKET_CONNECT_TIMEOUT = 1.0
REDIS_SOCKET_TIMEOUT = 1.0

PREFIXO_PADRAO = 'gc'


def configuracao_cache(redis_url, em_teste, prefixo=PREFIXO_PADRAO,
                       connect_timeout=REDIS_SOCKET_CONNECT_TIMEOUT,
                       socket_timeout=REDIS_SOCKET_TIMEOUT):
    """Dicionário para ``settings.CACHES`` conforme o ambiente."""
    redis_url = (redis_url or '').strip()
    if redis_url and not em_teste:
        return {
            'default': {
                'BACKEND': 'core.cache.RedisCacheTolerante',
                'LOCATION': redis_url,
                'KEY_PREFIX': prefixo or PREFIXO_PADRAO,
                'TIMEOUT': 300,
                'OPTIONS': {
                    'socket_connect_timeout': connect_timeout,
                    'socket_timeout': socket_timeout,
                },
            }
        }
    return {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'gestao-contrato',
        }
    }
