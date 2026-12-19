"""
D40 — 2ª via do boleto registrado no banco usa o título registrado (tela da
imobiliária, HU-08 RN-06).

Conta com cobrança registrada (C6/Sicoob/Inter): o download da "2ª via"
entrega o PDF do próprio título (guardado ou consultado no Cobrança_API),
sem gerar 2ª via local; o valor de hoje é só informativo. Conta offline
mantém a 2ª via com o valor de hoje.

Nenhum teste depende da hora do dia (datas relativas a `timezone.localdate()`).
"""
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from financeiro.models import StatusBoleto, TipoParcela
from financeiro.services.boleto_api_client import BoletoApiClient
from financeiro.services.boleto_service import BoletoService
from financeiro.services.carne_service import _pdf_boleto_registrado
from tests.fixtures.factories import (
    ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '33690.00009 00000.000000 00000.000000 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-registrado'
PDF_REGISTRADO = b'%PDF-1.4 titulo registrado'


@pytest.fixture
def cli(client):
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    return client


@pytest.fixture
def base(db):
    imobiliaria = ImobiliariaFactory()
    offline = ContaBancariaFactory(imobiliaria=imobiliaria, principal=True)
    registrada = ContaBancariaApiFactory(imobiliaria=imobiliaria, banco='336', provider='c6',
                                         principal=False)
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imobiliaria))
    parcela = contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by(
        'numero_parcela').first()
    parcela.data_vencimento = timezone.localdate() - timedelta(days=30)
    parcela.save()
    return {'offline': offline, 'registrada': registrada, 'parcela': parcela}


def _registrar(parcela, conta, pdf=PDF_REGISTRADO, status=StatusBoleto.REGISTRADO):
    parcela.conta_bancaria = conta
    parcela.provider = conta.provider
    parcela.cobranca_id = 'cob-42'
    parcela.nosso_numero = '4242'
    parcela.status_boleto = status
    parcela.linha_digitavel = LINHA
    parcela.pix_copia_cola = PIX
    parcela.valor_boleto = parcela.valor_atual
    parcela.boleto_pdf_db = pdf
    parcela.save()
    return parcela


def _url(parcela):
    return reverse('financeiro:segunda_via_boleto', args=[encode_id(parcela.pk)])


class TestTelaDaImobiliaria:
    def test_preview_mostra_o_titulo_registrado_e_valor_informativo(self, cli, base):
        p = _registrar(base['parcela'], base['registrada'])
        resp = cli.get(_url(p))
        html = resp.content.decode()
        assert resp.context['mudancas']['registrado_por_api'] is True
        assert 'cardBoletoRegistrado' in html and 'btnBaixarBoletoRegistrado' in html
        assert 'btnBaixarSegundaVia' not in html
        assert 'O banco acrescenta a multa e os juros registrados no momento do pagamento.' in html
        assert '(informativo)' in html
        assert LINHA in html and PIX in html

    def test_download_entrega_o_pdf_registrado_sem_2a_via_local(self, cli, base):
        p = _registrar(base['parcela'], base['registrada'])
        with patch.object(BoletoService, 'gerar_segunda_via') as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca') as consulta:
            resp = cli.get(_url(p) + '?download=1')
        assert resp.status_code == 200 and resp.content == PDF_REGISTRADO
        assert resp['Content-Type'] == 'application/pdf'
        sv.assert_not_called()
        consulta.assert_not_called()

    def test_download_sem_pdf_guardado_consulta_o_cobranca_api(self, cli, base):
        p = _registrar(base['parcela'], base['registrada'], pdf=None)
        with patch.object(BoletoService, 'gerar_segunda_via') as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca',
                             return_value={'sucesso': True, 'pdf_content': b'%PDF-c'}) as consulta:
            resp = cli.get(_url(p) + '?download=1')
        assert resp.status_code == 200 and resp.content == b'%PDF-c'
        sv.assert_not_called()
        assert consulta.call_args.args[0] == 'cob-42'

    def test_download_sem_pdf_volta_com_mensagem(self, cli, base):
        p = _registrar(base['parcela'], base['registrada'], pdf=None)
        with patch.object(BoletoService, 'gerar_segunda_via') as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca',
                             return_value={'sucesso': False, 'erro': 'x'}):
            resp = cli.get(_url(p) + '?download=1')
        assert resp.status_code == 302
        sv.assert_not_called()

    def test_titulo_inativo_nao_oferece_download(self, cli, base):
        p = _registrar(base['parcela'], base['registrada'], status=StatusBoleto.CANCELADO)
        html = cli.get(_url(p)).content.decode()
        assert 'btnBaixarBoletoRegistrado' not in html
        assert 'O boleto não está ativo' in html

    def test_offline_mantem_a_2a_via_local(self, cli, base):
        p = base['parcela']
        p.conta_bancaria = base['offline']
        p.nosso_numero = '12'
        p.status_boleto = StatusBoleto.GERADO
        p.save()
        html = cli.get(_url(p)).content.decode()
        assert 'btnBaixarSegundaVia' in html and 'cardBoletoRegistrado' not in html
        with patch.object(BoletoService, 'gerar_segunda_via',
                          return_value={'sucesso': True, 'pdf_content': b'%PDF-sv'}) as sv:
            resp = cli.get(_url(p) + '?download=1')
        assert resp.content == b'%PDF-sv'
        sv.assert_called_once()


class TestCarneUsaARegraCompartilhada:
    def test_carne_le_o_pdf_registrado_sem_gravar(self, base):
        p = _registrar(base['parcela'], base['registrada'], pdf=None)
        with patch.object(BoletoApiClient, 'consultar_cobranca',
                          return_value={'sucesso': True, 'pdf_content': b'%PDF-c'}):
            assert _pdf_boleto_registrado(p, base['registrada']) == b'%PDF-c'
        p.refresh_from_db()
        assert not p.boleto_pdf_db

    def test_carne_sem_pdf_levanta(self, base):
        p = _registrar(base['parcela'], base['registrada'], pdf=None)
        p.cobranca_id = ''
        p.save()
        with pytest.raises(RuntimeError):
            _pdf_boleto_registrado(p, base['registrada'])
