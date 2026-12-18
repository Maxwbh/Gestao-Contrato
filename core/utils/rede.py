"""
IP do cliente atrás de proxy reverso.

O ``X-Forwarded-For`` é uma lista em que cada proxy acrescenta, no fim, o
endereço de quem lhe enviou o pedido. Os primeiros valores vêm do próprio
cliente e podem ser forjados; só os últimos, postos pelos proxies da
plataforma, são confiáveis. Por isso o IP é lido **da direita para a
esquerda**, conforme ``settings.NUM_PROXIES`` (quantos proxies confiáveis há
na frente da aplicação; padrão 1: o proxy da plataforma acrescenta o IP real
do cliente como último valor).

O valor devolvido é sempre um IP válido ou ``None``: ``LogAcessoComprador``
grava o IP numa coluna ``inet`` do PostgreSQL, que recusa texto arbitrário.
"""
import ipaddress

from django.conf import settings


def _ip_valido(valor):
    """Normaliza ``valor`` para um IP (v4 ou v6) ou devolve None."""
    if not valor:
        return None
    valor = str(valor).strip()
    # "[2001:db8::1]:443" → "2001:db8::1"; "203.0.113.5:8080" → "203.0.113.5"
    if valor.startswith('[') and ']' in valor:
        valor = valor[1:valor.index(']')]
    elif valor.count(':') == 1 and '.' in valor:
        valor = valor.split(':', 1)[0]
    try:
        return str(ipaddress.ip_address(valor))
    except ValueError:
        return None


def _num_proxies():
    try:
        return max(int(getattr(settings, 'NUM_PROXIES', 1)), 0)
    except (TypeError, ValueError):
        return 1


def ip_do_cliente(request):
    """
    IP real do cliente.

    Com ``NUM_PROXIES = n > 0``, usa o n-ésimo valor do ``X-Forwarded-For``
    contado a partir da direita. Sem o cabeçalho, com menos valores do que
    proxies ou com valor inválido, usa ``REMOTE_ADDR``. Devolve ``None`` se
    nenhum dos dois for um IP válido.
    """
    meta = getattr(request, 'META', {}) or {}
    cabecalho = (getattr(settings, 'CLIENT_IP_HEADER', '') or '').strip()
    if cabecalho:
        ip = _ip_valido(meta.get(cabecalho))
        if ip:
            return ip
    n = _num_proxies()
    xff = meta.get('HTTP_X_FORWARDED_FOR', '')
    if n and xff:
        partes = [p.strip() for p in str(xff).split(',') if p.strip()]
        if len(partes) >= n:
            ip = _ip_valido(partes[-n])
            if ip:
                return ip
    return _ip_valido(meta.get('REMOTE_ADDR'))
