"""
IP real do cliente (core.utils.rede.ip_do_cliente).

O X-Forwarded-For é lido da DIREITA conforme NUM_PROXIES: os primeiros valores
vêm do cliente e podem ser forjados. O resultado é sempre um IP válido ou None
(LogAcessoComprador.ip_acesso é inet no PostgreSQL).
"""
import pytest
from django.test import RequestFactory

from core.utils.rede import ip_do_cliente


def _req(xff=None, remote='10.1.1.1'):
    req = RequestFactory().get('/')
    if xff is not None:
        req.META['HTTP_X_FORWARDED_FOR'] = xff
    if remote is None:
        req.META.pop('REMOTE_ADDR', None)
    else:
        req.META['REMOTE_ADDR'] = remote
    return req


@pytest.fixture(autouse=True)
def _um_proxy(settings):
    settings.NUM_PROXIES = 1
    settings.CLIENT_IP_HEADER = ''


def test_cabecalho_confiavel_tem_precedencia(settings):
    settings.CLIENT_IP_HEADER = 'HTTP_CF_CONNECTING_IP'
    req = _req('6.6.6.6, 198.51.100.7, 10.0.0.2')
    req.META['HTTP_CF_CONNECTING_IP'] = '198.51.100.7'
    assert ip_do_cliente(req) == '198.51.100.7'


def test_cabecalho_confiavel_ausente_ou_invalido_cai_no_xff(settings):
    settings.CLIENT_IP_HEADER = 'HTTP_CF_CONNECTING_IP'
    assert ip_do_cliente(_req('6.6.6.6, 203.0.113.5')) == '203.0.113.5'
    req = _req('6.6.6.6, 203.0.113.5')
    req.META['HTTP_CF_CONNECTING_IP'] = 'não-é-ip'
    assert ip_do_cliente(req) == '203.0.113.5'


def test_sem_cabecalho_configurado_ignora_cf(settings):
    req = _req('6.6.6.6, 203.0.113.5')
    req.META['HTTP_CF_CONNECTING_IP'] = '1.1.1.1'  # forjado fora da Cloudflare
    assert ip_do_cliente(req) == '203.0.113.5'


def test_sem_xff_usa_remote_addr():
    assert ip_do_cliente(_req()) == '10.1.1.1'


def test_um_proxy_usa_o_ultimo_valor():
    assert ip_do_cliente(_req('6.6.6.6, 203.0.113.5')) == '203.0.113.5'


def test_valor_forjado_a_esquerda_e_ignorado():
    assert ip_do_cliente(_req('1.2.3.4')) == '1.2.3.4'  # só o proxy pôs um valor
    assert ip_do_cliente(_req('forjado, 1.2.3.4, 203.0.113.5')) == '203.0.113.5'


def test_dois_proxies_conta_da_direita(settings):
    settings.NUM_PROXIES = 2
    assert ip_do_cliente(_req('6.6.6.6, 203.0.113.5, 10.0.0.2')) == '203.0.113.5'


def test_menos_valores_que_proxies_usa_remote_addr(settings):
    settings.NUM_PROXIES = 2
    assert ip_do_cliente(_req('203.0.113.5')) == '10.1.1.1'


def test_num_proxies_zero_ignora_xff(settings):
    settings.NUM_PROXIES = 0
    assert ip_do_cliente(_req('203.0.113.5')) == '10.1.1.1'


@pytest.mark.parametrize('xff', ['nao-e-ip', '<script>', '999.1.1.1', ' , '])
def test_valor_invalido_cai_no_remote_addr(xff):
    assert ip_do_cliente(_req(xff)) == '10.1.1.1'


def test_nada_valido_devolve_none():
    assert ip_do_cliente(_req('lixo', remote='lixo')) is None
    assert ip_do_cliente(_req(None, remote=None)) is None


def test_ipv6_e_porta():
    assert ip_do_cliente(_req('2001:db8::1')) == '2001:db8::1'
    assert ip_do_cliente(_req('[2001:db8::1]:443')) == '2001:db8::1'
    assert ip_do_cliente(_req('203.0.113.5:8080')) == '203.0.113.5'


def test_middleware_e_permissions_usam_o_mesmo_ip():
    from core.middleware import _get_ip
    req = _req('6.6.6.6, 203.0.113.5')
    assert _get_ip(req) == '203.0.113.5'
    assert _get_ip(_req('lixo', remote=None)) == 'unknown'


@pytest.mark.django_db
def test_log_de_acesso_grava_ip_valido():
    """ip_acesso é inet no PostgreSQL: texto arbitrário do XFF não chega lá."""
    from portal_comprador.models import AcessoComprador, LogAcessoComprador
    from portal_comprador.views import registrar_log_acesso
    from tests.fixtures.factories import CompradorFactory, UserFactory
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=CompradorFactory(), usuario=UserFactory())
    registrar_log_acesso(_req('nao-e-ip, tambem-nao'), acesso, 'teste')
    assert LogAcessoComprador.objects.get().ip_acesso == '10.1.1.1'


@pytest.mark.django_db
def test_auditoria_grava_ip_real():
    from django.contrib.auth.models import AnonymousUser
    from core.models import LogAuditoria, registrar_auditoria
    req = _req('6.6.6.6, 203.0.113.5')
    req.user = AnonymousUser()
    registrar_auditoria(req, 'teste', descricao='ip')
    assert LogAuditoria.objects.latest('pk').ip_address == '203.0.113.5'
