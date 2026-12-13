"""
HU-10 — Conciliação OFX: isolamento por imobiliária, empate (RN-03),
restrição de data, igualdade de nosso número e deduplicação por FITID.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from financeiro.models import HistoricoPagamento, Parcela
from financeiro.services.ofx_service import OFXService, OFXTransaction
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    HistoricoPagamentoFactory,
    ImobiliariaFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)

PARSE = 'financeiro.services.ofx_service._parse_via_brcobranca'


def _tx(valor, data=None, memo='', fitid='FIT-1', nosso_numero_extraido=None):
    tx = OFXTransaction()
    tx.tipo = 'CREDIT'
    tx.valor = Decimal(valor)
    tx.data = data
    tx.memo = memo
    tx.fitid = fitid
    tx.nosso_numero_extraido = nosso_numero_extraido
    return tx


def _contrato(imobiliaria):
    return ContratoFactory(imovel=ImovelFactory(imobiliaria=imobiliaria))


def _processar(transacoes, imobiliaria):
    with patch(PARSE, return_value=transacoes):
        return OFXService(imobiliaria=imobiliaria).processar(b'OFX')


@pytest.fixture
def imob(db):
    return ImobiliariaFactory()


# ---------------------------------------------------------------------------
# Item 2 — baixa indevida
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestOFXRegrasConciliacao:

    def test_valor_sem_data_compativel_nao_baixa(self, imob):
        """P4 antigo baixava por valor em qualquer data; agora exige a janela de data."""
        parcela = ParcelaFactory(
            contrato=_contrato(imob), data_vencimento=date(2026, 3, 5),
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        res = _processar([_tx('1234.56', data=date(2026, 7, 10))], imob)

        assert res['reconciliadas'] == 0
        assert res['parcelas_quitadas'] == []
        parcela.refresh_from_db()
        assert parcela.pago is False

    def test_transacao_sem_data_nao_baixa_por_valor(self, imob):
        parcela = ParcelaFactory(
            contrato=_contrato(imob), data_vencimento=date(2026, 3, 5),
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        res = _processar([_tx('1234.56', data=None)], imob)

        assert res['reconciliadas'] == 0
        parcela.refresh_from_db()
        assert parcela.pago is False

    def test_empate_por_valor_nao_baixa_e_marca_ambigua(self, imob):
        """RN-03/CT-05: duas parcelas de mesmo valor no mesmo período → não concilia."""
        p1 = ParcelaFactory(
            contrato=_contrato(imob), data_vencimento=date(2026, 3, 5),
            valor_original=Decimal('1200.00'), valor_atual=Decimal('1200.00'),
        )
        p2 = ParcelaFactory(
            contrato=_contrato(imob), data_vencimento=date(2026, 3, 8),
            valor_original=Decimal('1200.00'), valor_atual=Decimal('1200.00'),
        )
        res = _processar([_tx('1200.00', data=date(2026, 3, 10))], imob)

        assert res['reconciliadas'] == 0
        assert res['ambiguas'] == 1
        rec = res['resultados'][0]
        assert rec.confianca == 'AMBIGUA'
        assert rec.reconciliada is False
        assert set(rec.candidatos) == {p1.pk, p2.pk}
        for p in (p1, p2):
            p.refresh_from_db()
            assert p.pago is False

    def test_empate_por_numero_contrato_nao_baixa(self, imob):
        contrato = _contrato(imob)
        abertas = list(contrato.parcelas.filter(pago=False))
        assert len(abertas) > 1
        res = _processar(
            [_tx('999.99', data=date(2026, 3, 10), memo=f'PIX REF {contrato.numero_contrato}')],
            imob,
        )

        assert res['resultados'][0].confianca == 'AMBIGUA'
        assert not Parcela.objects.filter(contrato=contrato, pago=True).exists()

    def test_nosso_numero_no_memo_nao_casa_por_substring(self, imob):
        parcela = ParcelaFactory(
            contrato=_contrato(imob), nosso_numero='1234',
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        res = _processar([_tx('50.00', data=date(2026, 3, 10), memo='PAG 9912345 REF')], imob)

        assert res['reconciliadas'] == 0
        parcela.refresh_from_db()
        assert parcela.pago is False

    def test_nosso_numero_formatado_no_memo_casa_por_igualdade(self, imob):
        parcela = ParcelaFactory(
            contrato=_contrato(imob), nosso_numero='1234',
            nosso_numero_formatado='00001234-5',
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        res = _processar(
            [_tx('1234.56', data=date(2026, 3, 10), memo='PAG 00001234-5 REF CONTRATO')], imob,
        )

        assert res['reconciliadas'] == 1
        assert res['resultados'][0].confianca == 'ALTA'
        parcela.refresh_from_db()
        assert parcela.pago is True


# ---------------------------------------------------------------------------
# Item 3 — deduplicação e atomicidade
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestOFXDeduplicacaoEAtomicidade:

    def test_fitid_ja_importado_nao_conta_como_quitada(self, imob):
        HistoricoPagamentoFactory(fitid_ofx='FIT-DUP', origem_pagamento='OFX')
        parcela = ParcelaFactory(
            contrato=_contrato(imob), nosso_numero='0000077777',
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        res = _processar(
            [_tx('1234.56', data=date(2026, 3, 10), fitid='FIT-DUP',
                 nosso_numero_extraido='0000077777')],
            imob,
        )

        assert res['reconciliadas'] == 0
        assert res['parcelas_quitadas'] == []
        assert res['resultados'][0].reconciliada is False
        parcela.refresh_from_db()
        assert parcela.pago is False

    def test_falha_na_baixa_desfaz_e_registra_no_resultado(self, imob):
        parcela = ParcelaFactory(
            contrato=_contrato(imob), nosso_numero='0000088888',
            valor_original=Decimal('1234.56'), valor_atual=Decimal('1234.56'),
        )
        with patch.object(HistoricoPagamento.objects, 'create', side_effect=RuntimeError('falha simulada')):
            res = _processar(
                [_tx('1234.56', data=date(2026, 3, 10), nosso_numero_extraido='0000088888')],
                imob,
            )

        rec = res['resultados'][0]
        assert rec.reconciliada is False
        assert rec.confianca == 'ERRO'
        assert 'falha simulada' in rec.motivo
        assert res['parcelas_quitadas'] == []
        parcela.refresh_from_db()
        assert parcela.pago is False


# ---------------------------------------------------------------------------
# Item 1 — isolamento por imobiliária na view
# ---------------------------------------------------------------------------

@pytest.fixture
def cenario_tenant(db):
    acesso = AcessoUsuarioFactory(usuario=UserFactory())
    imob_propria = acesso.imobiliaria
    imob_alheia = ImobiliariaFactory()
    return acesso.usuario, imob_propria, imob_alheia


def _arquivo():
    return SimpleUploadedFile('extrato.ofx', b'OFXHEADER:100', content_type='application/x-ofx')


@pytest.mark.django_db
class TestOFXIsolamentoTenant:

    def test_get_lista_apenas_imobiliarias_do_usuario(self, client, cenario_tenant):
        user, propria, alheia = cenario_tenant
        client.force_login(user)
        resp = client.get(reverse('financeiro:upload_ofx'))
        assert resp.status_code == 200
        ids = {i.pk for i in resp.context['imobiliarias']}
        assert propria.pk in ids
        assert alheia.pk not in ids

    def test_post_sem_imobiliaria_e_recusado(self, client, cenario_tenant):
        user, propria, _ = cenario_tenant
        client.force_login(user)
        with patch(PARSE, return_value=[]) as parse:
            resp = client.post(reverse('financeiro:upload_ofx'), {'arquivo_ofx': _arquivo()})
        assert resp.status_code == 400
        parse.assert_not_called()

    def test_post_com_imobiliaria_de_outro_tenant_retorna_404(self, client, cenario_tenant):
        user, _, alheia = cenario_tenant
        parcela = ParcelaFactory(contrato=_contrato(alheia), nosso_numero='0000055555')
        client.force_login(user)
        with patch(PARSE, return_value=[
            _tx(str(parcela.valor_atual), data=date.today(), nosso_numero_extraido='0000055555'),
        ]):
            resp = client.post(reverse('financeiro:upload_ofx'), {
                'arquivo_ofx': _arquivo(), 'imobiliaria_id': str(alheia.pk),
            })
        assert resp.status_code == 404
        parcela.refresh_from_db()
        assert parcela.pago is False

    def test_post_com_imobiliaria_propria_nao_baixa_parcela_alheia(self, client, cenario_tenant):
        user, propria, alheia = cenario_tenant
        parcela = ParcelaFactory(contrato=_contrato(alheia), nosso_numero='0000066666')
        client.force_login(user)
        with patch(PARSE, return_value=[
            _tx(str(parcela.valor_atual), data=date.today(), nosso_numero_extraido='0000066666'),
        ]):
            resp = client.post(reverse('financeiro:upload_ofx'), {
                'arquivo_ofx': _arquivo(), 'imobiliaria_id': str(propria.pk),
            })
        assert resp.status_code == 200
        assert resp.json()['reconciliadas'] == 0
        parcela.refresh_from_db()
        assert parcela.pago is False
