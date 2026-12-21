"""
Cobrança_API no Render Free — cache no Redis, warm-up, tempos do portal e
decisão D40 (2ª via do boleto registrado no banco usa o título registrado).

- Cache: Redis com REDIS_URL fora dos testes; LocMem nos testes. Queda do
  Redis não derruba o login nem a 2ª via (falha aberta, com log).
- Warm-up: GET em segundo plano para o motor das parcelas da tela, no máximo
  uma vez por host na janela; nunca bloqueia nem derruba a página.
- Tempos: pior caso do portal abaixo dos 120 s do gunicorn (relógio falso,
  sem esperar de verdade).
- D40 no portal: boleto registrado entrega o PDF do título (guardado ou
  consultado), sem 2ª via local; conta offline mantém a 2ª via.

Nenhum teste depende da hora do dia: as datas são relativas a
`timezone.localdate()`, a mesma data das telas.
"""
import threading
import time as _time
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.validators import gerar_cpf_valido
from financeiro.models import Parcela, StatusBoleto
from financeiro.services import aquecimento_cobranca_api as aquecimento
from financeiro.services.boleto_api_client import BoletoApiClient
from financeiro.services.boleto_registrado import (
    API_INTERATIVA_LIMITE_TOTAL, boleto_registrado_por_api, cliente_api_interativo,
)
from financeiro.services.boleto_service import BoletoService
from gestao_contrato.cache_config import configuracao_cache
from portal_comprador import views as portal_views
from portal_comprador.models import AcessoComprador, LogAcessoComprador
from tests.fixtures.factories import (
    CompradorFactory, ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

GUNICORN_TIMEOUT = 120
LINHA = '33690.00009 00000.000000 00000.000000 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-pix-registrado'
PDF_REGISTRADO = b'%PDF-1.4 titulo registrado'
PDF_CONSULTA = b'%PDF-1.4 consultado no Cobranca_API'
SEGUNDA_VIA = 'financeiro.services.boleto_service.BoletoService.gerar_segunda_via'
URL_OFFLINE = 'https://offline.cobranca.test'
URL_REGISTRADO = 'https://registrado.cobranca.test'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _hoje():
    return timezone.localdate()


@pytest.fixture
def cenario(client):
    comprador = CompradorFactory()
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    client.force_login(acesso.usuario)
    contrato = ContratoFactory(comprador=comprador, numero_contrato='CTR-RF')
    offline = ContaBancariaFactory(imobiliaria=contrato.imobiliaria)
    registrada = ContaBancariaApiFactory(imobiliaria=contrato.imobiliaria, banco='336',
                                         provider='c6', principal=False)
    return {'client': client, 'comprador': comprador, 'acesso': acesso, 'contrato': contrato,
            'offline': offline, 'registrada': registrada,
            'parcelas': list(contrato.parcelas.order_by('numero_parcela'))}


def _boleto_offline(parcela, conta, dias=-20):
    parcela.data_vencimento = _hoje() + timedelta(days=dias)
    parcela.conta_bancaria = conta
    parcela.nosso_numero = f'NN{parcela.pk}'
    parcela.status_boleto = StatusBoleto.GERADO
    parcela.linha_digitavel = LINHA
    parcela.boleto_pdf_db = b'%PDF-1.4 boleto offline'
    parcela.save()
    return parcela


def _boleto_registrado(parcela, conta, dias=-20, pdf=PDF_REGISTRADO, cobranca_id='cob-1',
                       status=StatusBoleto.REGISTRADO):
    parcela.data_vencimento = _hoje() + timedelta(days=dias)
    parcela.conta_bancaria = conta
    parcela.provider = conta.provider
    parcela.cobranca_id = cobranca_id
    parcela.nosso_numero = f'R{parcela.pk}'
    parcela.status_boleto = status
    parcela.linha_digitavel = LINHA
    parcela.pix_copia_cola = PIX
    parcela.valor_boleto = parcela.valor_atual
    parcela.boleto_pdf_db = pdf
    parcela.save()
    return parcela


def _url_sv(pk):
    return reverse('portal_comprador:download_segunda_via', args=[pk])


class Relogio:
    """Relógio falso: `sleep` e as chamadas HTTP simuladas só avançam o ponteiro."""

    def __init__(self):
        self.t = 1000.0
        self.inicio = self.t

    def monotonic(self):
        return self.t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += max(0, s)

    @property
    def decorrido(self):
        return self.t - self.inicio

    def modulo(self):
        return SimpleNamespace(monotonic=self.monotonic, time=self.time, sleep=self.sleep)


# =============================================================================
# 1. Cache no Redis (escolha pelo ambiente) e queda do Redis
# =============================================================================

class TestEscolhaDoCache:
    def test_com_redis_url_fora_dos_testes_usa_redis_tolerante(self):
        c = configuracao_cache('redis://red-xyz:6379', em_teste=False, prefixo='gc')['default']
        assert c['BACKEND'] == 'core.cache.RedisCacheTolerante'
        assert c['LOCATION'] == 'redis://red-xyz:6379'
        assert c['KEY_PREFIX'] == 'gc'
        assert c['OPTIONS']['socket_connect_timeout'] <= 2
        assert c['OPTIONS']['socket_timeout'] <= 2

    def test_backend_e_o_redis_do_django(self):
        from django.core.cache.backends.redis import RedisCache
        from core.cache import RedisCacheTolerante
        assert issubclass(RedisCacheTolerante, RedisCache)

    def test_nos_testes_usa_locmem_mesmo_com_redis_url(self):
        c = configuracao_cache('redis://red-xyz:6379', em_teste=True)['default']
        assert c['BACKEND'] == 'django.core.cache.backends.locmem.LocMemCache'

    def test_sem_redis_url_usa_locmem(self):
        for url in ('', None, '   '):
            c = configuracao_cache(url, em_teste=False)['default']
            assert c['BACKEND'] == 'django.core.cache.backends.locmem.LocMemCache'

    def test_suite_roda_com_locmem(self):
        assert settings.EM_TESTE is True
        assert settings.CACHES['default']['BACKEND'].endswith('LocMemCache')


class TestRedisForaDoAr:
    """Backend real apontando para uma porta sem Redis: degrada, não levanta."""

    @pytest.fixture
    def redis_fora(self):
        from core.cache import RedisCacheTolerante
        return RedisCacheTolerante('redis://127.0.0.1:1/0', {
            'KEY_PREFIX': 'gc', 'OPTIONS': {'socket_connect_timeout': 0.5, 'socket_timeout': 0.5},
        })

    def test_operacoes_viram_cache_vazio(self, redis_fora, caplog):
        inicio = _time.monotonic()
        with caplog.at_level('WARNING', logger='core.cache'):
            assert redis_fora.get('k', 'padrao') == 'padrao'
            assert redis_fora.add('k', 1, 60) is True       # falha aberta
            assert redis_fora.incr('k') == 1
            redis_fora.set('k', 1, 60)
            assert redis_fora.delete('k') is False
            assert redis_fora.get_many(['a', 'b']) == {}
        assert _time.monotonic() - inicio < 10  # sem novas tentativas demoradas

    def test_sem_novas_tentativas_automaticas(self, redis_fora):
        retry = redis_fora._options['retry']
        assert retry.get_retries() == 0


@pytest.fixture
def conta_portal(client):
    comprador = CompradorFactory(cpf=gerar_cpf_valido(), email='rf@exemplo.com')
    doc = ''.join(ch for ch in comprador.cpf if ch.isdigit())
    usuario = UserFactory(username=f'comprador_{doc}', password='SenhaForte@123',
                          email=comprador.email)
    AcessoComprador.objects.create(comprador=comprador, usuario=usuario, email_verificado=True)
    return doc


def _cache_quebrado():
    quebrado = MagicMock()
    for nome in ('get', 'add', 'incr', 'set', 'delete', 'delete_many', 'get_many'):
        getattr(quebrado, nome).side_effect = ConnectionError('Redis fora do ar')
    return quebrado


class TestLoginSemCache:
    def test_login_certo_entra_com_o_cache_fora(self, client, conta_portal, caplog):
        quebrado = _cache_quebrado()
        with patch('portal_comprador.seguranca.cache', quebrado), \
                patch('core.utils.limites.cache', quebrado), \
                patch('portal_comprador.views.cache', quebrado), \
                caplog.at_level('WARNING'):
            resp = client.post('/portal/login/', {'documento': conta_portal,
                                                  'senha': 'SenhaForte@123'})
        assert resp.status_code == 302 and resp.url == '/portal/'
        assert any('cache indisponível' in r.getMessage() for r in caplog.records)

    def test_login_errado_nao_da_500_com_o_cache_fora(self, client, conta_portal):
        quebrado = _cache_quebrado()
        with patch('portal_comprador.seguranca.cache', quebrado), \
                patch('core.utils.limites.cache', quebrado), \
                patch('portal_comprador.views.cache', quebrado):
            for _ in range(7):  # passa do limite de 5 por IP: sem cache, não bloqueia
                resp = client.post('/portal/login/', {'documento': conta_portal, 'senha': 'errada'})
                assert resp.status_code == 200
        assert 'CPF/CNPJ ou senha inválidos.' in resp.content.decode()

    def test_helpers_de_limite_falham_aberto(self):
        from portal_comprador import seguranca
        quebrado = _cache_quebrado()
        with patch('portal_comprador.seguranca.cache', quebrado), \
                patch('core.utils.limites.cache', quebrado):
            assert seguranca.limite_excedido('x', 0, 60) is False
            assert seguranca.tentativas('x') == 0
            assert seguranca.documento_bloqueado('123') is False
            seguranca.registrar_falha_login('123')
            seguranca.limpar_falhas_login('123')


class TestTravaSemCache:
    def test_segunda_via_sai_com_o_cache_fora(self, cenario):
        p = _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        with patch('portal_comprador.views.cache', _cache_quebrado()), \
                patch(SEGUNDA_VIA, return_value={'sucesso': True, 'pdf_content': b'%PDF-sv'}):
            resp = cenario['client'].post(_url_sv(p.pk))
        assert resp.status_code == 200 and resp.content == b'%PDF-sv'


# =============================================================================
# 2. Warm-up do Cobrança_API
# =============================================================================

class TestWarmUp:
    @pytest.fixture(autouse=True)
    def _ligado(self, settings):
        settings.COBRANCA_API_AQUECIMENTO = True
        settings.COBRANCA_API_AQUECIMENTO_JANELA = 240
        settings.COBRANCA_API_AQUECIMENTO_TIMEOUT = 7

    def test_dispara_uma_vez_por_janela_e_nao_bloqueia(self):
        liberar = threading.Event()
        chamadas = []

        def get_lento(url, timeout=None, **kw):
            chamadas.append((url, timeout))
            liberar.wait(5)  # o serviço "dormindo" segura o pedido
            return SimpleNamespace(status_code=200)

        with patch('requests.get', side_effect=get_lento):
            inicio = _time.monotonic()
            assert aquecimento.aquecer(f'{URL_OFFLINE}/api/health') is True
            assert _time.monotonic() - inicio < 1  # a página não espera o serviço
            # mesma janela, mesmo host: não dispara de novo (nem com outro caminho)
            assert aquecimento.aquecer(f'{URL_OFFLINE}/api/health') is False
            assert aquecimento.aquecer(f'{URL_OFFLINE}/') is False
            liberar.set()
            for t in threading.enumerate():
                if t.name == 'warmup-offline.cobranca.test':
                    t.join(5)
        assert chamadas == [(f'{URL_OFFLINE}/api/health', 7)]  # timeout curto, sem retry
        assert cache.get('warmup:offline.cobranca.test') == 1

    def test_falha_do_servico_nao_propaga(self):
        with patch('requests.get', side_effect=requests.ConnectionError('dormindo')):
            assert aquecimento.aquecer(f'{URL_REGISTRADO}/') is True
            for t in threading.enumerate():
                if t.name.startswith('warmup-'):
                    t.join(5)

    def test_desligado_nao_dispara(self, settings):
        settings.COBRANCA_API_AQUECIMENTO = False
        with patch('threading.Thread') as th:
            assert aquecimento.aquecer(f'{URL_OFFLINE}/api/health') is False
        th.assert_not_called()

    def test_sem_cache_dispara_mesmo_assim(self):
        with patch.object(aquecimento, 'cache', _cache_quebrado()), \
                patch('threading.Thread') as th:
            assert aquecimento.aquecer(f'{URL_OFFLINE}/api/health') is True
        th.return_value.start.assert_called_once()

    @override_settings(BRCOBRANCA_URL=URL_OFFLINE, BOLETO_API_URL=URL_REGISTRADO,
                       BOLETO_API_HEALTH_PATH='')
    def test_painel_acorda_o_motor_offline(self, cenario):
        _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        with patch.object(aquecimento, 'aquecer', return_value=True) as aq:
            resp = cenario['client'].get(reverse('portal_comprador:dashboard'))
        assert resp.status_code == 200
        assert [c.args[0] for c in aq.call_args_list] == [f'{URL_OFFLINE}/api/health']

    @override_settings(BRCOBRANCA_URL=URL_OFFLINE, BOLETO_API_URL=URL_REGISTRADO,
                       BOLETO_API_HEALTH_PATH='health')
    def test_meus_boletos_acorda_o_motor_registrado(self, cenario):
        _boleto_registrado(cenario['parcelas'][0], cenario['registrada'])
        with patch.object(aquecimento, 'aquecer', return_value=True) as aq:
            resp = cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert resp.status_code == 200
        urls = [c.args[0] for c in aq.call_args_list]
        assert f'{URL_REGISTRADO}/health' in urls

    @override_settings(BRCOBRANCA_URL=URL_OFFLINE, BOLETO_API_URL=URL_REGISTRADO)
    def test_gerar_boleto_de_conta_registrada_acorda_o_registrado(self, cenario):
        p = cenario['parcelas'][0]
        p.data_vencimento = _hoje() - timedelta(days=5)
        p.conta_bancaria = cenario['registrada']
        p.save()
        with patch.object(aquecimento, 'aquecer', return_value=True) as aq:
            cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert f'{URL_REGISTRADO}/' in [c.args[0] for c in aq.call_args_list]

    def test_nada_a_pagar_nao_acorda(self, cenario):
        Parcela.objects.filter(contrato=cenario['contrato']).update(pago=True)
        with patch.object(aquecimento, 'aquecer', return_value=True) as aq:
            resp = cenario['client'].get(reverse('portal_comprador:dashboard'))
        assert resp.status_code == 200
        aq.assert_not_called()

    def test_erro_no_warm_up_nao_derruba_a_pagina(self, cenario):
        _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        with patch.object(aquecimento, 'urls_dos_motores', side_effect=RuntimeError('x')):
            assert cenario['client'].get(reverse('portal_comprador:dashboard')).status_code == 200
            assert cenario['client'].get(reverse('portal_comprador:meus_boletos')).status_code == 200


def test_warm_up_desligado_nos_testes():
    assert settings.COBRANCA_API_AQUECIMENTO is False


# =============================================================================
# 3. Tempos do portal abaixo dos 120 s do gunicorn
# =============================================================================

class TestTempos:
    def test_aritmetica_offline(self):
        pior_2a_via = (portal_views.SEGUNDA_VIA_TIMEOUT * portal_views.SEGUNDA_VIA_TENTATIVAS
                       + portal_views.SEGUNDA_VIA_ESPERA_ACORDAR)
        assert pior_2a_via == 100 < GUNICORN_TIMEOUT
        # cobre um cold start de ~60 s: 1ª chamada + espera
        assert portal_views.SEGUNDA_VIA_TIMEOUT + portal_views.SEGUNDA_VIA_ESPERA_ACORDAR >= 70
        pior_gerar = pior_2a_via + portal_views.SEGUNDA_VIA_TIMEOUT_DEPOIS_DA_EMISSAO
        assert pior_gerar <= portal_views.ORCAMENTO_PORTAL_SEGUNDOS < GUNICORN_TIMEOUT

    def test_aritmetica_registrado(self):
        cli = portal_views._cliente_api_portal()
        sem_teto = (cli.timeout * cli.max_tentativas
                    + sum(cli.delay_inicial * 2 ** i for i in range(cli.max_tentativas - 1)))
        assert sem_teto < GUNICORN_TIMEOUT
        assert cli.limite_total == API_INTERATIVA_LIMITE_TOTAL < GUNICORN_TIMEOUT
        # o padrão do settings (30 s × 3 + backoff, sem teto) não é o do portal
        padrao = BoletoApiClient()
        assert padrao.limite_total is None

    def test_offline_pior_caso_com_relogio_falso(self):
        """Motor dormindo: 1ª chamada esgota, espera acordar, 2ª chamada esgota."""
        rel = Relogio()

        def get(url, params=None, headers=None, timeout=None, **kw):
            if url.endswith('/api/health'):
                if rel.decorrido >= 69:  # acorda na última consulta: pior caso para a 2ª chamada
                    rel.t += 0.1
                    return SimpleNamespace(status_code=200)
                rel.t += timeout
                raise requests.ConnectionError('dormindo')
            rel.t += timeout
            raise requests.Timeout('sem resposta')

        servico = portal_views._servico_boletos_portal()
        with patch('financeiro.services.boleto_service.time', rel.modulo()), \
                patch('financeiro.services.boleto_service.requests.get', side_effect=get), \
                patch.object(BoletoService, '_validar_dados_boleto',
                             return_value={'valido': True, 'erros': []}):
            r = servico._chamar_api_boleto('banco_brasil', {'valor': 1.0})
        assert r['sucesso'] is False
        assert rel.decorrido <= 101 < GUNICORN_TIMEOUT

    def test_espera_do_cold_start_nao_passa_do_limite(self):
        rel = Relogio()

        def get(url, timeout=None, **kw):
            rel.t += timeout
            raise requests.ConnectionError('dormindo')

        servico = BoletoService()
        servico.cold_start_wait = 60
        with patch('financeiro.services.boleto_service.time', rel.modulo()), \
                patch('financeiro.services.boleto_service.requests.get', side_effect=get):
            assert servico._aguardar_api_acordar() is False
        assert rel.decorrido <= 60.5

    def test_cliente_registrado_respeita_o_teto_total(self):
        rel = Relogio()
        timeouts = []

        def request(method, url, timeout=None, **kw):
            timeouts.append(timeout)
            rel.t += timeout
            raise requests.Timeout('dormindo')

        cli = cliente_api_interativo()
        with patch('financeiro.services.boleto_api_client.time', rel.modulo()), \
                patch('financeiro.services.boleto_api_client.requests.request',
                      side_effect=request):
            # credencial + emissão + consulta do PDF na mesma requisição
            for _ in range(3):
                assert cli.consultar_cobranca('cob-1', 't', 'c6')['sucesso'] is False
        assert max(timeouts) <= cli.timeout
        assert rel.decorrido <= API_INTERATIVA_LIMITE_TOTAL < GUNICORN_TIMEOUT

    def test_pdf_depois_da_emissao_usa_o_que_resta(self, cenario):
        p = _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        with patch(SEGUNDA_VIA) as sv:
            assert portal_views._gerar_pdf_segunda_via(
                p, cenario['offline'], depois_da_emissao=True, restante=3) == {}
        sv.assert_not_called()
        visto = {}

        def gerar(servico, parcela, conta, data_referencia=None):
            visto.update(timeout=servico.timeout, tentativas=servico.max_tentativas,
                         acordar=servico.cold_start_wait)
            return {'sucesso': True, 'pdf_content': b'%PDF'}

        with patch.object(BoletoService, 'gerar_segunda_via', autospec=True, side_effect=gerar):
            portal_views._gerar_pdf_segunda_via(p, cenario['offline'], depois_da_emissao=True,
                                                restante=7.5)
        assert visto == {'timeout': 7.5, 'tentativas': 1, 'acordar': 0}


# =============================================================================
# 4. D40 — 2ª via do boleto registrado no portal
# =============================================================================

class TestRegraUnica:
    def test_provider_da_parcela_ou_da_conta(self, cenario):
        p = cenario['parcelas'][0]
        assert boleto_registrado_por_api(p) is False                    # sem conta: offline
        assert boleto_registrado_por_api(p, cenario['registrada']) is True
        assert boleto_registrado_por_api(p, cenario['offline']) is False
        p.provider = 'brcobranca'  # legado offline
        assert boleto_registrado_por_api(p, cenario['registrada']) is False
        p.provider = 'inter'
        assert boleto_registrado_por_api(p, cenario['offline']) is True


class TestPortalBoletoRegistrado:
    def test_entrega_o_pdf_guardado_sem_2a_via_local(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'])
        with patch(SEGUNDA_VIA) as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = cenario['client'].post(_url_sv(p.pk))
        assert resp.status_code == 200 and resp.content == PDF_REGISTRADO
        assert resp['Content-Type'] == 'application/pdf'
        assert 'boleto_CTR-RF_' in resp['Content-Disposition']
        sv.assert_not_called()
        consulta.assert_not_called()
        assert LogAcessoComprador.objects.filter(
            acesso_comprador=cenario['acesso'], pagina_acessada=f'boleto_registrado_{p.pk}').exists()

    def test_sem_pdf_guardado_consulta_com_os_tempos_do_portal(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'], pdf=None)
        visto = {}

        def consultar(cli, cobranca_id, tenant_id, provider, bapi_token=None):
            visto.update(timeout=cli.timeout, tentativas=cli.max_tentativas,
                         teto=cli.limite_total, cobranca_id=cobranca_id, provider=provider)
            return {'sucesso': True, 'pdf_content': PDF_CONSULTA}

        with patch(SEGUNDA_VIA) as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca', autospec=True,
                             side_effect=consultar):
            resp = cenario['client'].post(_url_sv(p.pk))
        assert resp.status_code == 200 and resp.content == PDF_CONSULTA
        sv.assert_not_called()
        assert visto['cobranca_id'] == 'cob-1' and visto['provider'] == 'c6'
        assert visto['teto'] < GUNICORN_TIMEOUT
        assert visto['timeout'] * visto['tentativas'] < GUNICORN_TIMEOUT
        p.refresh_from_db()
        assert bytes(p.boleto_pdf_db) == PDF_CONSULTA  # o próximo download não depende do serviço

    def test_consulta_falha_mensagem_simples_sem_2a_via_local(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'], pdf=None)
        with patch(SEGUNDA_VIA) as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca',
                             return_value={'sucesso': False, 'erro': 'timeout'}):
            resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        assert resp.status_code == 503
        assert resp.json()['erro'] == portal_views.MSG_BOLETO_REGISTRADO_SEM_PDF
        sv.assert_not_called()
        assert cache.get(portal_views._chave_trava_segunda_via(p.pk)) is None

    @pytest.mark.parametrize('status', [StatusBoleto.CANCELADO, StatusBoleto.BAIXADO,
                                        StatusBoleto.PROTESTADO])
    def test_bloqueios_de_pagamento_valem(self, cenario, status):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'], status=status)
        resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        assert resp.status_code == 400
        assert b'%PDF' not in resp.content

    def test_parcela_de_outro_comprador_nao_e_servida(self, cenario):
        outro = ContratoFactory(numero_contrato='CTR-OUTRO')
        conta = ContaBancariaApiFactory(imobiliaria=outro.imobiliaria, provider='c6')
        p = _boleto_registrado(outro.parcelas.order_by('numero_parcela').first(), conta)
        resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        assert resp.status_code == 404

    def test_tela_oferece_o_titulo_registrado(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'], pdf=None)
        html = cenario['client'].get(
            reverse('portal_comprador:meus_boletos') + '?status=vencidos').content.decode()
        assert f'data-boleto-registrado="{p.pk}"' in html
        assert f'data-segunda-via="{p.pk}"' not in html
        assert 'Gerar 2ª via atualizada' not in html
        assert 'o banco acrescenta a multa e os juros no momento do pagamento' in html
        assert 'só para informação' in html
        assert LINHA in html and PIX in html

    def test_tela_com_pdf_guardado_baixa_direto(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'])
        html = cenario['client'].get(
            reverse('portal_comprador:meus_boletos') + '?status=vencidos').content.decode()
        assert reverse('portal_comprador:download_boleto', args=[p.pk]) in html
        assert f'data-segunda-via="{p.pk}"' not in html

    def test_api_da_2a_via_marca_registrado(self, cenario):
        p = _boleto_registrado(cenario['parcelas'][0], cenario['registrada'])
        resp = cenario['client'].post(
            reverse('portal_comprador:api_portal_segunda_via', args=[p.pk]))
        dados = resp.json()
        assert dados['registrado'] is True
        assert dados['linha_digitavel'] == LINHA and dados['pix_copia_cola'] == PIX
        assert dados['valor_total'] > dados['valor_original']  # informativo

    def test_gerar_boleto_registrado_vencido_entrega_o_titulo(self, cenario):
        p = cenario['parcelas'][0]
        p.data_vencimento = _hoje() - timedelta(days=10)
        p.conta_bancaria = cenario['registrada']
        p.save()
        visto = {}

        def registrar(cli, tenant_id, provider, account_config, cobranca, bapi_token=None):
            visto.update(teto=cli.limite_total, timeout=cli.timeout)
            return {'sucesso': True, 'cobranca_id': 'cob-novo', 'nosso_numero': '777',
                    'nosso_numero_formatado': '777', 'nosso_numero_dv': '',
                    'linha_digitavel': LINHA, 'codigo_barras': '3369' * 11,
                    'pix_copia_cola': PIX, 'pix_qrcode': '', 'valor': Decimal('1.00'),
                    'pdf_content': PDF_REGISTRADO}

        with patch.object(BoletoApiClient, 'registrar_cobranca', autospec=True,
                          side_effect=registrar), patch(SEGUNDA_VIA) as sv:
            resp = cenario['client'].post(
                reverse('portal_comprador:gerar_boleto_portal', args=[p.pk]))
        assert resp.status_code == 200 and resp.content == PDF_REGISTRADO
        assert 'boleto_CTR-RF_' in resp['Content-Disposition']
        sv.assert_not_called()
        assert visto['teto'] == API_INTERATIVA_LIMITE_TOTAL
        p.refresh_from_db()
        assert p.cobranca_id == 'cob-novo' and p.provider == 'c6'


class TestPortalOfflineMantem2aVia:
    def test_offline_gera_a_2a_via_local(self, cenario):
        p = _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        with patch(SEGUNDA_VIA, return_value={'sucesso': True, 'pdf_content': b'%PDF-sv'}) as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = cenario['client'].post(_url_sv(p.pk))
        assert resp.status_code == 200 and resp.content == b'%PDF-sv'
        assert 'segunda_via_' in resp['Content-Disposition']
        sv.assert_called_once()
        consulta.assert_not_called()

    def test_tela_offline_mantem_o_botao_da_2a_via(self, cenario):
        p = _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        html = cenario['client'].get(
            reverse('portal_comprador:meus_boletos') + '?status=vencidos').content.decode()
        assert f'data-segunda-via="{p.pk}"' in html
        assert f'data-boleto-registrado="{p.pk}"' not in html

    def test_api_da_2a_via_offline_nao_marca_registrado(self, cenario):
        p = _boleto_offline(cenario['parcelas'][0], cenario['offline'])
        resp = cenario['client'].post(
            reverse('portal_comprador:api_portal_segunda_via', args=[p.pk]))
        assert resp.json()['registrado'] is False
