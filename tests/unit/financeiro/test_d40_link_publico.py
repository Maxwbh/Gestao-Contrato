"""
D40 no link público do boleto (/b/<token>/, D33) e render.yaml sem o
brcobranca-api.

Boleto registrado no banco (C6/Sicoob/Inter): a página nunca gera 2ª via
local; oferece o PDF do próprio título (guardado ou consultado no
Cobrança_API com os tempos do portal), a linha digitável e o Pix, com o valor
atualizado só como informação. Conta offline: comportamento de antes. As
regras da D33 (prazo, invalidação, registro de acesso) continuam valendo.

Nenhum teste depende da hora do dia (datas relativas a `timezone.localdate()`).
"""
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from django.core.cache import cache
from django.utils import timezone

from financeiro.models import AcessoBoletoPublico, Parcela, StatusBoleto, TipoParcela
from financeiro.services.boleto_api_client import BoletoApiClient
from financeiro.services.boleto_registrado import (
    API_INTERATIVA_LIMITE_TOTAL, API_INTERATIVA_TIMEOUT,
)
from financeiro.services.boleto_service import BoletoService
from tests.fixtures.factories import (
    ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '33690.00009 00000.000000 00000.000000 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-registrado'
PDF_REGISTRADO = b'%PDF-1.4 titulo registrado'
PDF_OFFLINE = b'%PDF-1.4 boleto offline'
PDF_CONSULTADO = b'%PDF-1.4 consultado no cobranca_api'

AQUECER = 'financeiro.services.aquecimento_cobranca_api.aquecer_para_parcelas'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def base(db):
    imobiliaria = ImobiliariaFactory()
    offline = ContaBancariaFactory(imobiliaria=imobiliaria, principal=True,
                                   provider='pycobranca')
    registrada = ContaBancariaApiFactory(imobiliaria=imobiliaria, banco='336', provider='c6',
                                         principal=False)
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imobiliaria))
    parcela = contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by(
        'numero_parcela').first()
    parcela.data_vencimento = timezone.localdate() - timedelta(days=30)
    parcela.save()
    return {'offline': offline, 'registrada': registrada, 'parcela': parcela}


def _emitir(parcela, conta, pdf, cobranca_id='cob-42', pix=PIX):
    parcela.conta_bancaria = conta
    parcela.provider = conta.provider
    parcela.cobranca_id = cobranca_id
    parcela.nosso_numero = '4242'
    parcela.status_boleto = StatusBoleto.REGISTRADO
    parcela.linha_digitavel = LINHA
    parcela.pix_copia_cola = pix
    parcela.valor_boleto = parcela.valor_atual
    parcela.boleto_pdf_db = pdf
    parcela.save()
    return parcela


def _pagina(parcela):
    return parcela.get_link_publico()


def _download(parcela):
    return parcela.get_link_publico() + 'download/'


@pytest.fixture
def sem_geracao_local():
    """Falha se alguém tentar gerar boleto/2ª via local no link público."""
    with patch.object(BoletoService, 'gerar_segunda_via',
                      side_effect=AssertionError('2ª via local')) as segunda, \
            patch.object(BoletoService, 'gerar_boleto',
                         side_effect=AssertionError('boleto local')) as boleto:
        yield segunda, boleto


# ---------------------------------------------------------------------------
# Página pública
# ---------------------------------------------------------------------------

class TestPaginaRegistrado:
    def test_mostra_o_titulo_e_valor_atualizado_so_informativo(self, client, base,
                                                               sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], PDF_REGISTRADO)
        with patch(AQUECER) as aquecer:
            resp = client.get(_pagina(p))
        assert resp.status_code == 200
        html = resp.content.decode()
        assert resp.context['registrado'] is True
        assert resp.context['pdf_disponivel'] is True
        assert 'avisoBoletoRegistrado' in html
        assert 'o banco acrescenta a multa e os juros no momento do pagamento' in html
        assert 'valorAtualizadoInformativo' in html
        assert LINHA in html and PIX in html
        assert 'btnAbrirPdf' in html
        # O destaque é o valor do título; o valor de hoje aparece só como informação.
        assert resp.context['valores_hoje']['vencido'] is True
        assert 'Valor para pagamento hoje' not in html
        # PDF já guardado: nada para acordar.
        aquecer.assert_not_called()
        # Acesso registrado (D33 / S-03).
        assert AcessoBoletoPublico.objects.filter(parcela=p).count() == 1

    def test_sem_pdf_guardado_acorda_o_cobranca_api(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None)
        with patch(AQUECER) as aquecer:
            resp = client.get(_pagina(p))
        assert resp.status_code == 200
        assert resp.context['pdf_disponivel'] is True
        aquecer.assert_called_once()
        assert [x.pk for x in aquecer.call_args.args[0]] == [p.pk]

    def test_sem_pdf_e_sem_cobranca_nao_oferece_pdf(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None, cobranca_id='')
        with patch(AQUECER) as aquecer:
            resp = client.get(_pagina(p))
        html = resp.content.decode()
        assert resp.context['pdf_disponivel'] is False
        assert 'btnAbrirPdf' not in html and 'semPdfRegistrado' in html
        assert LINHA in html
        aquecer.assert_not_called()

    def test_a_vencer_nao_mostra_valor_informativo(self, client, base):
        p = base['parcela']
        p.data_vencimento = timezone.localdate() + timedelta(days=10)
        p = _emitir(p, base['registrada'], PDF_REGISTRADO)
        html = client.get(_pagina(p)).content.decode()
        assert 'avisoBoletoRegistrado' in html
        assert 'valorAtualizadoInformativo' not in html


class TestPaginaOffline:
    def test_mantem_o_valor_de_hoje(self, client, base):
        p = _emitir(base['parcela'], base['offline'], PDF_OFFLINE, cobranca_id='')
        with patch(AQUECER) as aquecer:
            resp = client.get(_pagina(p))
        html = resp.content.decode()
        assert resp.status_code == 200
        assert resp.context['registrado'] is False
        assert resp.context['pdf_disponivel'] is True
        assert 'avisoBoletoRegistrado' not in html
        assert 'valorAtualizadoInformativo' not in html
        assert 'Valor para pagamento hoje' in html
        assert 'btnAbrirPdf' in html
        aquecer.assert_not_called()


# ---------------------------------------------------------------------------
# Download do PDF
# ---------------------------------------------------------------------------

class TestDownloadRegistrado:
    def test_pdf_guardado_sem_consultar(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], PDF_REGISTRADO)
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = client.get(_download(p))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert resp.content == PDF_REGISTRADO
        assert resp['Cache-Control'] == 'private, no-store'
        consulta.assert_not_called()

    def test_consulta_com_os_tempos_do_portal_e_grava(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None)
        clientes = []

        def _consulta(self, *args, **kwargs):
            clientes.append(self)
            return {'sucesso': True, 'pdf_content': PDF_CONSULTADO}

        with patch.object(BoletoApiClient, 'consultar_cobranca', autospec=True,
                          side_effect=_consulta) as consulta:
            resp = client.get(_download(p))
            assert resp.status_code == 200
            assert resp.content == PDF_CONSULTADO
            assert consulta.call_args.args[1] == 'cob-42'
            assert clientes[0].timeout == API_INTERATIVA_TIMEOUT
            assert clientes[0].limite_total == API_INTERATIVA_LIMITE_TOTAL
            # Gravado na parcela: o próximo download não depende do serviço.
            p.refresh_from_db()
            assert bytes(p.boleto_pdf_db) == PDF_CONSULTADO
            resp = client.get(_download(p))
            assert resp.content == PDF_CONSULTADO
            assert consulta.call_count == 1
        # A trava foi solta.
        from portal_comprador.views import _chave_trava_segunda_via
        assert cache.get(_chave_trava_segunda_via(p.pk)) is None

    def test_consulta_falha_nao_gera_2a_via_local(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None)
        with patch.object(BoletoApiClient, 'consultar_cobranca',
                          return_value={'sucesso': False, 'erro': 'timeout'}):
            resp = client.get(_download(p))
        assert resp.status_code == 503
        assert 'linha digitável ou o Pix' in resp.content.decode()
        segunda, boleto = sem_geracao_local
        segunda.assert_not_called()
        boleto.assert_not_called()
        p.refresh_from_db()
        assert not p.boleto_pdf_db

    def test_sem_pdf_e_sem_cobranca(self, client, base, sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None, cobranca_id='')
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = client.get(_download(p))
        assert resp.status_code == 404
        consulta.assert_not_called()

    def test_consulta_em_andamento_responde_409(self, client, base, sem_geracao_local):
        from portal_comprador.views import _chave_trava_segunda_via
        p = _emitir(base['parcela'], base['registrada'], None)
        cache.add(_chave_trava_segunda_via(p.pk), 'outro', 60)
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = client.get(_download(p))
        assert resp.status_code == 409
        consulta.assert_not_called()


class TestDownloadOffline:
    def test_serve_o_pdf_emitido(self, client, base):
        p = _emitir(base['parcela'], base['offline'], PDF_OFFLINE, cobranca_id='')
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = client.get(_download(p))
        assert resp.status_code == 200
        assert resp.content == PDF_OFFLINE
        consulta.assert_not_called()


# ---------------------------------------------------------------------------
# D33 intacta para o boleto registrado
# ---------------------------------------------------------------------------

class TestD33Registrado:
    @pytest.mark.parametrize('campos', [
        {'pago': True},
        {'status_boleto': StatusBoleto.PAGO},
        {'status_boleto': StatusBoleto.CANCELADO},
        {'status_boleto': StatusBoleto.BAIXADO},
    ])
    def test_invalidado_responde_404_sem_consultar(self, client, base, campos,
                                                   sem_geracao_local):
        p = _emitir(base['parcela'], base['registrada'], None)
        Parcela.objects.filter(pk=p.pk).update(**campos)
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta, \
                patch(AQUECER) as aquecer:
            assert client.get(_pagina(p)).status_code == 404
            assert client.get(_download(p)).status_code == 404
        consulta.assert_not_called()
        aquecer.assert_not_called()

    def test_link_vencido_responde_404(self, client, base, sem_geracao_local):
        p = base['parcela']
        p.data_vencimento = timezone.localdate() - timedelta(days=200)
        p = _emitir(p, base['registrada'], None)
        Parcela.objects.filter(pk=p.pk).update(
            token_expira_em=timezone.now() - timedelta(days=1))
        with patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            assert client.get(_pagina(p)).status_code == 404
            assert client.get(_download(p)).status_code == 404
        consulta.assert_not_called()

    def test_reemissao_invalida_o_link_anterior(self, client, base):
        from financeiro.services.boleto_publico import invalidar_link
        p = _emitir(base['parcela'], base['registrada'], PDF_REGISTRADO)
        antigo = _pagina(p)
        invalidar_link(p)
        p.save(update_fields=['token_publico'])
        assert client.get(antigo).status_code == 404
        assert client.get(antigo + 'download/').status_code == 404


# ---------------------------------------------------------------------------
# render.yaml
# ---------------------------------------------------------------------------

class TestRenderYaml:
    @pytest.fixture
    def blueprint(self):
        raiz = Path(__file__).resolve().parents[3]
        return yaml.safe_load((raiz / 'render.yaml').read_text(encoding='utf-8'))

    def test_sem_brcobranca_api(self, blueprint):
        nomes = [s['name'] for s in blueprint['services']]
        assert 'brcobranca-api' not in nomes
        assert {'gestao-contrato-web', 'evolution-api-test', 'gestao-contrato-redis'} <= set(nomes)
        assert not any(s.get('dockerfilePath') == './Dockerfile.brcobranca'
                       for s in blueprint['services'])

    def test_urls_do_cobranca_api_definidas_no_painel(self, blueprint):
        web = next(s for s in blueprint['services'] if s['name'] == 'gestao-contrato-web')
        env = {e['key']: e for e in web['envVars']}
        for chave in ('BRCOBRANCA_URL', 'BOLETO_API_URL', 'BOLETO_API_HEALTH_PATH'):
            assert env[chave] == {'key': chave, 'sync': False}
        # Nenhuma variável aponta para o serviço removido.
        for s in blueprint['services']:
            for e in s.get('envVars', []):
                assert (e.get('fromService') or {}).get('name') != 'brcobranca-api'
                assert 'brcobranca-api' not in str(e.get('value', ''))
