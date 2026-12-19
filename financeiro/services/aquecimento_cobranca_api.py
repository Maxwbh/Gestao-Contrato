"""
Warm-up do Cobrança_API (Render Free).

O Cobrança_API roda no plano gratuito do Render, que dorme depois de ~15 min
sem tráfego e leva até ~1 min para acordar. Quando o comprador abre o painel
ou "Meus boletos" com algo a pagar, o portal manda, em segundo plano, um GET
para o motor que a 2ª via (ou o "Gerar boleto") vai usar. Quando ele clicar,
o serviço já está acordado (ou acordando).

- Offline (pyCobrança, conta `pycobranca`): ``BRCOBRANCA_URL`` + ``/api/health``
  (o mesmo health do ``BoletoService``).
- Registrado (C6/Sicoob/Inter): ``BOLETO_API_URL`` + ``BOLETO_API_HEALTH_PATH``
  (vazio = a URL base).

Regras: thread daemon, timeout curto, sem nova tentativa; no máximo um
disparo por host a cada ``COBRANCA_API_AQUECIMENTO_JANELA`` segundos (240 por
padrão), contado no cache compartilhado (``warmup:<host>``). Nunca bloqueia
nem derruba a página: qualquer erro fica no log.
"""
import logging
import threading
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


def url_saude_offline():
    base = (getattr(settings, 'BRCOBRANCA_URL', '') or '').rstrip('/')
    return f'{base}/api/health' if base else ''


def url_saude_registrado():
    base = (getattr(settings, 'BOLETO_API_URL', '') or '').rstrip('/')
    if not base:
        return ''
    caminho = (getattr(settings, 'BOLETO_API_HEALTH_PATH', '') or '').strip()
    if caminho and not caminho.startswith('/'):
        caminho = '/' + caminho
    return f'{base}{caminho}' if caminho else f'{base}/'


def _ping(url, timeout):
    import requests
    try:
        resp = requests.get(url, timeout=timeout)
        logger.info('Warm-up do Cobrança_API: %s respondeu %s', url, resp.status_code)
    except Exception as e:  # noqa: BLE001 — o pedido já acordou o serviço (ou não há o que fazer)
        logger.info('Warm-up do Cobrança_API: %s sem resposta em %ss (%s)', url, timeout, e)


def aquecer(url):
    """
    Dispara o GET de warm-up para `url` em segundo plano, se o host não foi
    aquecido na janela. True quando disparou. Nunca levanta exceção.
    """
    if not url or not getattr(settings, 'COBRANCA_API_AQUECIMENTO', False):
        return False
    try:
        host = urlsplit(url).netloc
        if not host:
            return False
        janela = int(getattr(settings, 'COBRANCA_API_AQUECIMENTO_JANELA', 240))
        try:
            if not cache.add(f'warmup:{host}', 1, janela):
                return False
        except Exception as e:  # noqa: BLE001 — sem cache: dispara (o GET é barato)
            logger.warning('Warm-up do Cobrança_API sem cache (%s); disparando mesmo assim.', e)
        timeout = int(getattr(settings, 'COBRANCA_API_AQUECIMENTO_TIMEOUT', 10))
        threading.Thread(target=_ping, args=(url, timeout), daemon=True,
                         name=f'warmup-{host}').start()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning('Warm-up do Cobrança_API não disparado para %s: %s', url, e)
        return False


def urls_dos_motores(parcelas):
    """
    URLs de saúde dos motores que as parcelas usam: registrado quando o boleto
    é (ou será, pela conta efetiva) registrado no banco (D40), offline nos
    demais casos.
    """
    from financeiro.services.boleto_registrado import boleto_registrado_por_api
    urls = []
    for p in parcelas:
        try:
            conta = None
            if not p.provider and not p.conta_bancaria_id:
                conta = p.conta_efetiva()  # parcela ainda sem boleto: conta da emissão
            url = (url_saude_registrado() if boleto_registrado_por_api(p, conta)
                   else url_saude_offline())
        except Exception as e:  # noqa: BLE001
            logger.debug('Warm-up: motor da parcela pk=%s não identificado: %s',
                         getattr(p, 'pk', None), e)
            continue
        if url and url not in urls:
            urls.append(url)
    return urls


def aquecer_para_parcelas(parcelas):
    """
    Acorda os motores das parcelas (uma vez por host na janela). Devolve as
    URLs disparadas. Nunca levanta exceção.
    """
    if not getattr(settings, 'COBRANCA_API_AQUECIMENTO', False):
        return []
    try:
        return [u for u in urls_dos_motores(parcelas) if aquecer(u)]
    except Exception as e:  # noqa: BLE001
        logger.warning('Warm-up do Cobrança_API falhou: %s', e)
        return []
