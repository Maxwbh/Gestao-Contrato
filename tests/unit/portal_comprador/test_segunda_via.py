"""
HU-08 — 2ª via do boleto pelo Portal do Comprador.

Antes da correção a API chamava BoletoService.gerar_segunda_via(parcela)
sem a conta bancária (argumento obrigatório) e devolvia campos que o
front-end não usa; o botão "2ª Via" sempre falhava.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone

from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ParcelaFactory,
    UserFactory,
)

SERVICE = 'financeiro.services.boleto_service.BoletoService.gerar_segunda_via'


@pytest.fixture
def portal(client):
    comprador = CompradorFactory()
    usuario = UserFactory()
    AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=usuario)
    client.force_login(usuario)
    contrato = ContratoFactory(comprador=comprador)
    conta = ContaBancariaFactory(imobiliaria=contrato.imobiliaria)
    parcela = ParcelaFactory(
        contrato=contrato,
        data_vencimento=timezone.localdate() - timedelta(days=10),
        nosso_numero='00000123',
    )
    return {'client': client, 'contrato': contrato, 'conta': conta, 'parcela': parcela}


def _api(pk):
    return f'/portal/api/boletos/{pk}/segunda-via/'


def _download(pk):
    return f'/portal/boletos/{pk}/segunda-via/'


@pytest.mark.django_db
class TestApiSegundaVia:
    def test_devolve_url_download_e_valor_atualizado(self, portal):
        parcela = portal['parcela']
        resp = portal['client'].post(_api(parcela.pk))
        assert resp.status_code == 200
        data = resp.json()
        assert data['sucesso'] is True
        assert data['url_download'] == _download(parcela.pk)
        juros, multa = parcela.calcular_juros_multa(timezone.localdate())
        assert Decimal(str(data['valor_total'])) == (parcela.valor_atual + juros + multa).quantize(Decimal('0.01'))

    def test_parcela_paga_400(self, portal):
        parcela = portal['parcela']
        parcela.pago = True
        parcela.save()
        resp = portal['client'].post(_api(parcela.pk))
        assert resp.status_code == 400

    def test_sem_nosso_numero_400(self, portal):
        parcela = portal['parcela']
        parcela.nosso_numero = ''
        parcela.save()
        resp = portal['client'].post(_api(parcela.pk))
        assert resp.status_code == 400

    def test_sem_conta_bancaria_400(self, portal):
        portal['contrato'].imobiliaria.contas_bancarias.all().delete()
        resp = portal['client'].post(_api(portal['parcela'].pk))
        assert resp.status_code == 400
        assert 'conta' in resp.json()['erro'].lower()

    def test_parcela_de_outro_comprador_404(self, portal):
        outra = ParcelaFactory(nosso_numero='999')
        resp = portal['client'].post(_api(outra.pk))
        assert resp.status_code == 404

    def test_get_nao_permitido(self, portal):
        resp = portal['client'].get(_api(portal['parcela'].pk))
        assert resp.status_code == 405


@pytest.mark.django_db
class TestDownloadSegundaVia:
    def test_gera_pdf_com_a_conta_da_imobiliaria(self, portal):
        parcela = portal['parcela']
        with patch(SERVICE, return_value={'sucesso': True, 'pdf_content': b'%PDF-1.4 x'}) as m:
            resp = portal['client'].post(_download(parcela.pk))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert 'segunda_via_' in resp['Content-Disposition']
        assert resp.content.startswith(b'%PDF')
        args, kwargs = m.call_args
        assert args[0].pk == parcela.pk
        assert args[1] == portal['conta']

    def test_prefere_a_conta_que_emitiu_o_boleto(self, portal):
        parcela = portal['parcela']
        emissora = ContaBancariaFactory(imobiliaria=portal['contrato'].imobiliaria, principal=False)
        parcela.conta_bancaria = emissora
        parcela.save()
        with patch(SERVICE, return_value={'sucesso': True, 'pdf_content': b'%PDF'}) as m:
            portal['client'].post(_download(parcela.pk))
        assert m.call_args[0][1] == emissora

    def test_falha_do_servico_redireciona_com_mensagem(self, portal):
        with patch(SERVICE, return_value={'sucesso': False, 'erro': 'x'}):
            resp = portal['client'].post(_download(portal['parcela'].pk))
        assert resp.status_code == 302
        assert resp.url.endswith('/portal/boletos/')

    def test_parcela_de_outro_comprador_nao_gera(self, portal):
        outra = ParcelaFactory(nosso_numero='999')
        with patch(SERVICE) as m:
            resp = portal['client'].post(_download(outra.pk))
        assert resp.status_code == 302
        m.assert_not_called()

    def test_requer_login(self, client, portal):
        client.logout()
        resp = client.post(_download(portal['parcela'].pk))
        assert resp.status_code == 302
        assert '/portal/login' in resp.url
