"""
HU-10 — Conciliação OFX: isolamento por imobiliária, empate (RN-03),
restrição de data, igualdade de nosso número e deduplicação por FITID.

Decisões D04 (janela de ±5 dias corridos) e D05 (critérios 1 a 5 e escolha
manual), e os bugs da conferência: reimportação sem baixa em dobro, FITID por
imobiliária e simulação que de fato simula.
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
        p1 = ParcelaFactory(contrato=contrato, data_vencimento=date(2026, 3, 8),
                            valor_original=Decimal('999.99'), valor_atual=Decimal('999.99'))
        p2 = ParcelaFactory(contrato=contrato, data_vencimento=date(2026, 3, 12),
                            valor_original=Decimal('999.99'), valor_atual=Decimal('999.99'))
        res = _processar(
            [_tx('999.99', data=date(2026, 3, 10), memo=f'PIX REF {contrato.numero_contrato}')],
            imob,
        )

        rec = res['resultados'][0]
        assert rec.confianca == 'AMBIGUA'
        assert set(rec.candidatos) == {p1.pk, p2.pk}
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
        HistoricoPagamentoFactory(
            parcela=ParcelaFactory(contrato=_contrato(imob), pago=True),
            fitid_ofx='FIT-DUP', origem_pagamento='OFX',
        )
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


# ---------------------------------------------------------------------------
# D04/D05 — critérios de identificação, na ordem
# ---------------------------------------------------------------------------

def _parcela(contrato, vencimento, valor='1000.00', **kw):
    return ParcelaFactory(contrato=contrato, data_vencimento=vencimento,
                          valor_original=Decimal(valor), valor_atual=Decimal(valor), **kw)


@pytest.mark.django_db
class TestOFXCriterios:

    # Critério 1 — nosso número único e valor compatível → automático
    def test_criterio1_nosso_numero_e_valor_compativel_baixa(self, imob):
        p = _parcela(_contrato(imob), date(2026, 3, 10), nosso_numero='0000011111')
        res = _processar([_tx('1000.00', data=date(2026, 3, 10), fitid='F1',
                              nosso_numero_extraido='0000011111')], imob)

        rec = res['resultados'][0]
        assert (rec.confianca, rec.criterio, rec.reconciliada) == ('ALTA', 1, True)
        p.refresh_from_db()
        assert p.pago is True
        assert HistoricoPagamento.objects.get(parcela=p).fitid_ofx == 'F1'

    def test_criterio1_aceita_juros_e_multa_ate_a_data_do_credito(self, imob):
        p = _parcela(_contrato(imob), date(2026, 3, 1), nosso_numero='0000011112')
        # 10 dias de atraso: multa 2% (20,00) + juros 1% a.m. (3,33)
        res = _processar([_tx('1023.33', data=date(2026, 3, 11),
                              nosso_numero_extraido='0000011112')], imob)

        assert res['resultados'][0].confianca == 'ALTA'
        p.refresh_from_db()
        assert p.pago is True

    def test_criterio1_nao_usa_a_janela_de_5_dias(self, imob):
        """Identificador bancário único segue regra própria (D04)."""
        p = _parcela(_contrato(imob), date(2026, 1, 10), nosso_numero='0000011113')
        # pago 50 dias antes do vencimento, valor exato
        res = _processar([_tx('1000.00', data=date(2025, 11, 21),
                              nosso_numero_extraido='0000011113')], imob)

        assert res['resultados'][0].confianca == 'ALTA'
        p.refresh_from_db()
        assert p.pago is True

    def test_criterio1_valor_incompativel_so_sugere(self, imob):
        p = _parcela(_contrato(imob), date(2026, 3, 10), nosso_numero='0000011114')
        res = _processar([_tx('400.00', data=date(2026, 3, 10),
                              nosso_numero_extraido='0000011114')], imob)

        rec = res['resultados'][0]
        assert rec.confianca == 'SUGERIDA'
        assert rec.candidatos == [p.pk]
        assert rec.reconciliada is False
        p.refresh_from_db()
        assert p.pago is False

    # Critério 2 — contrato, valor e vencimento compatíveis → automático
    def test_criterio2_contrato_valor_e_vencimento_baixa(self, imob):
        contrato = _contrato(imob)
        p = _parcela(contrato, date(2026, 3, 8))
        _parcela(contrato, date(2026, 4, 8))  # fora da janela
        res = _processar([_tx('1000.00', data=date(2026, 3, 12),
                              memo=f'PIX {contrato.numero_contrato}')], imob)

        rec = res['resultados'][0]
        assert (rec.confianca, rec.criterio, rec.parcela.pk) == ('MEDIA', 2, p.pk)
        p.refresh_from_db()
        assert p.pago is True

    def test_criterio2_fora_da_janela_nao_baixa(self, imob):
        contrato = _contrato(imob)
        p = _parcela(contrato, date(2026, 3, 1))
        res = _processar([_tx('1000.00', data=date(2026, 3, 7),  # 6 dias
                              memo=f'PIX {contrato.numero_contrato}')], imob)

        assert res['resultados'][0].confianca == 'NAO_ENCONTRADA'
        p.refresh_from_db()
        assert p.pago is False

    # Critério 3 — valor ±0,10 e vencimento ±5 dias → só sugere
    @pytest.mark.parametrize('vencimento, credito, esperado', [
        (date(2026, 1, 31), date(2026, 2, 2), 'SUGERIDA'),        # meses diferentes
        (date(2026, 1, 1), date(2026, 1, 30), 'NAO_ENCONTRADA'),  # mesmo mês, 29 dias
        (date(2026, 1, 10), date(2026, 1, 15), 'SUGERIDA'),       # 5 dias (limite)
        (date(2026, 1, 10), date(2026, 1, 16), 'NAO_ENCONTRADA'),  # 6 dias
        (date(2026, 1, 15), date(2026, 1, 10), 'SUGERIDA'),       # 5 dias antes
    ])
    def test_criterio3_janela_de_5_dias_corridos(self, imob, vencimento, credito, esperado):
        p = _parcela(_contrato(imob), vencimento)
        res = _processar([_tx('1000.00', data=credito)], imob)

        assert res['resultados'][0].confianca == esperado
        p.refresh_from_db()
        assert p.pago is False  # critério 3 nunca baixa

    def test_criterio3_tolerancia_de_10_centavos(self, imob):
        p = _parcela(_contrato(imob), date(2026, 3, 10))
        res = _processar([
            _tx('1000.10', data=date(2026, 3, 10), fitid='A'),
            _tx('999.89', data=date(2026, 3, 10), fitid='B'),
        ], imob)

        sugerida, fora = res['resultados']
        assert sugerida.confianca == 'SUGERIDA'
        assert sugerida.criterio == 3
        assert sugerida.candidatos == [p.pk]
        assert fora.confianca == 'NAO_ENCONTRADA'
        assert res['reconciliadas'] == 0
        assert res['sugeridas'] == 1
        p.refresh_from_db()
        assert p.pago is False

    # Critério 4 — várias candidatas → escolha manual, nunca a mais antiga
    def test_criterio4_varias_candidatas_nao_escolhe_a_mais_antiga(self, imob):
        contrato = _contrato(imob)
        antiga = _parcela(contrato, date(2026, 12, 10))
        nova = _parcela(contrato, date(2026, 12, 15))
        res = _processar([_tx('1000.00', data=date(2026, 12, 12),
                              memo=f'PIX {contrato.numero_contrato}')], imob)

        rec = res['resultados'][0]
        assert (rec.confianca, rec.criterio) == ('AMBIGUA', 4)
        assert rec.parcela is None
        assert set(rec.candidatos) == {antiga.pk, nova.pk}
        assert not Parcela.objects.filter(pk__in=[antiga.pk, nova.pk], pago=True).exists()

    # Critério 5 — nenhuma candidata → pendente de identificação
    def test_criterio5_nenhuma_candidata_fica_pendente(self, imob):
        _parcela(_contrato(imob), date(2026, 3, 10))
        res = _processar([_tx('5555.55', data=date(2026, 3, 10))], imob)

        rec = res['resultados'][0]
        assert (rec.confianca, rec.criterio) == ('NAO_ENCONTRADA', 5)
        assert 'Pendente de identificação' in rec.motivo
        assert res['pendentes'] == 1


# ---------------------------------------------------------------------------
# Bugs da conferência (HU-10)
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestOFXReimportacao:
    """(a) Reimportar o arquivo depois de resolver a AMBIGUA não dá baixa em dobro."""

    def test_resolvida_pela_tela_comum_nao_baixa_a_vizinha(self, imob):
        contrato = _contrato(imob)
        p1 = _parcela(contrato, date(2026, 12, 10))
        p2 = _parcela(contrato, date(2026, 12, 15))
        extrato = [_tx('1000.00', data=date(2026, 12, 12), fitid='FIT-R1',
                       memo=f'PIX {contrato.numero_contrato}')]
        assert _processar(extrato, imob)['resultados'][0].confianca == 'AMBIGUA'

        # Operador resolve pela tela comum de pagamento (sem FITID)
        p1.registrar_pagamento(valor_pago=Decimal('1000.00'), data_pagamento=date(2026, 12, 12))
        HistoricoPagamentoFactory(parcela=p1, valor_pago=Decimal('1000.00'))

        res = _processar(extrato, imob)
        rec = res['resultados'][0]
        assert rec.reconciliada is False
        assert rec.confianca == 'SUGERIDA'
        p2.refresh_from_db()
        assert p2.pago is False

    def test_nosso_numero_de_parcela_ja_paga_nao_baixa_outra(self, imob):
        contrato = _contrato(imob)
        paga = _parcela(contrato, date(2026, 12, 10), nosso_numero='0000099999')
        paga.registrar_pagamento(valor_pago=Decimal('1000.00'), data_pagamento=date(2026, 12, 10))
        vizinha = _parcela(contrato, date(2026, 12, 12))

        res = _processar([_tx('1000.00', data=date(2026, 12, 10), fitid='FIT-NN',
                              memo=f'PIX {contrato.numero_contrato}',
                              nosso_numero_extraido='0000099999')], imob)

        assert res['resultados'][0].confianca == 'JA_PAGA'
        vizinha.refresh_from_db()
        assert vizinha.pago is False

    def test_reimportacao_depois_da_escolha_manual_e_duplicada(self, client, cenario_tenant):
        user, propria, _ = cenario_tenant
        contrato = _contrato(propria)
        p1 = _parcela(contrato, date(2026, 12, 10))
        p2 = _parcela(contrato, date(2026, 12, 15))
        extrato = [_tx('1000.00', data=date(2026, 12, 12), fitid='FIT-R2',
                       memo=f'PIX {contrato.numero_contrato}')]
        client.force_login(user)

        item = _upload(client, extrato, propria).json()['resultados'][0]
        assert item['confianca'] == 'AMBIGUA'
        resp = client.post(reverse('financeiro:ofx_conciliar_manual'),
                           {'token': item['token_escolha'], 'parcela_id': p1.pk})
        assert resp.status_code == 200

        dados = _upload(client, extrato, propria).json()
        assert dados['resultados'][0]['confianca'] == 'DUPLICADA'
        assert dados['reconciliadas'] == 0
        p2.refresh_from_db()
        assert p2.pago is False


@pytest.mark.django_db
class TestOFXFitidPorImobiliaria:
    """(b) O FITID é verificado só na imobiliária da importação."""

    def test_fitid_de_outra_imobiliaria_nao_bloqueia_nem_revela(self, imob):
        outra = ImobiliariaFactory()
        HistoricoPagamentoFactory(
            parcela=ParcelaFactory(contrato=_contrato(outra), pago=True),
            fitid_ofx='0001', origem_pagamento='OFX',
        )
        p = _parcela(_contrato(imob), date(2026, 3, 10), nosso_numero='0000044444')

        res = _processar([_tx('1000.00', data=date(2026, 3, 10), fitid='0001',
                              nosso_numero_extraido='0000044444')], imob)

        rec = res['resultados'][0]
        assert rec.confianca == 'ALTA'
        assert res['duplicadas'] == 0
        p.refresh_from_db()
        assert p.pago is True

    def test_fitid_repetido_no_mesmo_arquivo_e_duplicado(self, imob):
        contrato = _contrato(imob)
        p1 = _parcela(contrato, date(2026, 3, 10), nosso_numero='0000044445')
        p2 = _parcela(contrato, date(2026, 3, 11), nosso_numero='0000044446')
        res = _processar([
            _tx('1000.00', data=date(2026, 3, 10), fitid='X', nosso_numero_extraido='0000044445'),
            _tx('1000.00', data=date(2026, 3, 11), fitid='X', nosso_numero_extraido='0000044446'),
        ], imob)

        assert [r.confianca for r in res['resultados']] == ['ALTA', 'DUPLICADA']
        p1.refresh_from_db()
        p2.refresh_from_db()
        assert (p1.pago, p2.pago) == (True, False)


@pytest.mark.django_db
class TestOFXSimulacao:
    """(c) A simulação executa a identificação completa e não grava nada."""

    def test_simulacao_mostra_o_que_seria_baixado_sem_gravar(self, client, cenario_tenant):
        user, propria, _ = cenario_tenant
        contrato = _contrato(propria)
        p = _parcela(contrato, date(2026, 3, 10), nosso_numero='0000033333')
        a1 = _parcela(contrato, date(2026, 4, 8), valor='700.00')
        a2 = _parcela(contrato, date(2026, 4, 9), valor='700.00')
        client.force_login(user)

        dados = _upload(client, [
            _tx('1000.00', data=date(2026, 3, 10), fitid='S1', nosso_numero_extraido='0000033333'),
            _tx('700.00', data=date(2026, 4, 10), fitid='S2'),
        ], propria, dry_run='1').json()

        assert dados['dry_run'] is True
        assert dados['reconciliadas'] == 1
        assert dados['ambiguas'] == 1
        baixa, ambigua = dados['resultados']
        assert baixa['simulada'] is True
        assert baixa['parcela']['id'] == p.pk
        assert set(ambigua['candidatos']) == {a1.pk, a2.pk}
        assert baixa['token_escolha'] is None and ambigua['token_escolha'] is None
        p.refresh_from_db()
        assert p.pago is False
        assert not HistoricoPagamento.objects.filter(fitid_ofx__in=['S1', 'S2']).exists()


# ---------------------------------------------------------------------------
# D05 — escolha manual na tela de resultado
# ---------------------------------------------------------------------------

def _upload(client, transacoes, imobiliaria, dry_run=''):
    with patch(PARSE, return_value=transacoes):
        return client.post(reverse('financeiro:upload_ofx'), {
            'arquivo_ofx': _arquivo(), 'imobiliaria_id': str(imobiliaria.pk), 'dry_run': dry_run,
        })


@pytest.fixture
def ambigua(client, cenario_tenant):
    """Upload com um crédito AMBIGUA na imobiliária do usuário logado."""
    user, propria, alheia = cenario_tenant
    contrato = _contrato(propria)
    p1 = _parcela(contrato, date(2026, 12, 10))
    p2 = _parcela(contrato, date(2026, 12, 15))
    client.force_login(user)
    item = _upload(client, [_tx('1000.00', data=date(2026, 12, 12), fitid='FIT-M',
                                memo=f'PIX {contrato.numero_contrato}')], propria).json()['resultados'][0]
    return {'user': user, 'propria': propria, 'alheia': alheia, 'contrato': contrato,
            'p1': p1, 'p2': p2, 'item': item}


def _confirmar(client, token, parcela_id):
    return client.post(reverse('financeiro:ofx_conciliar_manual'),
                       {'token': token, 'parcela_id': parcela_id})


@pytest.mark.django_db
class TestOFXEscolhaManual:

    def test_resultado_lista_candidatas_com_dados_para_a_escolha(self, ambigua):
        item, contrato = ambigua['item'], ambigua['contrato']
        assert item['confianca'] == 'AMBIGUA'
        assert item['token_escolha']
        linhas = {c['id']: c for c in item['candidatas']}
        assert set(linhas) == {ambigua['p1'].pk, ambigua['p2'].pk}
        c1 = linhas[ambigua['p1'].pk]
        assert c1['numero_contrato'] == contrato.numero_contrato
        assert c1['numero_parcela'] == ambigua['p1'].numero_parcela
        assert c1['vencimento'] == '2026-12-10'
        assert c1['valor'] == '1000.00'

    def test_confirmar_baixa_a_parcela_escolhida_com_fitid_e_auditoria(self, client, ambigua):
        from core.models import LogAuditoria
        p1, p2 = ambigua['p1'], ambigua['p2']

        resp = _confirmar(client, ambigua['item']['token_escolha'], p2.pk)

        assert resp.status_code == 200, resp.content
        p1.refresh_from_db()
        p2.refresh_from_db()
        assert (p1.pago, p2.pago) == (False, True)
        assert p2.valor_pago == Decimal('1000.00')
        assert p2.data_pagamento == date(2026, 12, 12)
        hist = HistoricoPagamento.objects.get(parcela=p2)
        assert (hist.origem_pagamento, hist.fitid_ofx) == ('OFX', 'FIT-M')
        log = LogAuditoria.objects.get(entidade='Parcela', entidade_pk=p2.pk)
        assert log.usuario == ambigua['user']
        assert log.acao == 'PAGAMENTO'
        assert 'FIT-M' in log.descricao
        assert 'escolhida entre as candidatas' in log.descricao

    def test_parcela_de_outra_imobiliaria_retorna_404(self, client, ambigua):
        alheia = _parcela(_contrato(ambigua['alheia']), date(2026, 12, 12))

        resp = _confirmar(client, ambigua['item']['token_escolha'], alheia.pk)

        assert resp.status_code == 404
        alheia.refresh_from_db()
        assert alheia.pago is False
        assert not HistoricoPagamento.objects.filter(fitid_ofx='FIT-M').exists()

    def test_token_adulterado_e_recusado(self, client, ambigua):
        resp = _confirmar(client, ambigua['item']['token_escolha'] + 'x', ambigua['p1'].pk)
        assert resp.status_code == 400
        assert not HistoricoPagamento.objects.filter(fitid_ofx='FIT-M').exists()

    def test_token_de_outro_usuario_retorna_404(self, client, ambigua):
        propria = ambigua['propria']
        outro = AcessoUsuarioFactory(usuario=UserFactory(), imobiliaria=propria,
                                     contabilidade=propria.contabilidade).usuario
        client.force_login(outro)
        resp = _confirmar(client, ambigua['item']['token_escolha'], ambigua['p1'].pk)
        assert resp.status_code == 404
        ambigua['p1'].refresh_from_db()
        assert ambigua['p1'].pago is False

    def test_mesmo_credito_nao_baixa_duas_parcelas(self, client, ambigua):
        token = ambigua['item']['token_escolha']
        assert _confirmar(client, token, ambigua['p1'].pk).status_code == 200

        resp = _confirmar(client, token, ambigua['p2'].pk)

        assert resp.status_code == 409
        assert 'já foi conciliado' in resp.json()['erro']
        ambigua['p2'].refresh_from_db()
        assert ambigua['p2'].pago is False

    def test_parcela_ja_paga_e_recusada(self, client, ambigua):
        p1 = ambigua['p1']
        p1.registrar_pagamento(valor_pago=Decimal('1000.00'), data_pagamento=date(2026, 12, 11))

        resp = _confirmar(client, ambigua['item']['token_escolha'], p1.pk)

        assert resp.status_code == 409
        assert not HistoricoPagamento.objects.filter(fitid_ofx='FIT-M').exists()

    def test_falha_na_auditoria_desfaz_a_baixa(self, client, ambigua):
        from core.models import LogAuditoria
        p1 = ambigua['p1']
        with patch.object(LogAuditoria.objects, 'create', side_effect=RuntimeError('falha')):
            resp = _confirmar(client, ambigua['item']['token_escolha'], p1.pk)

        assert resp.status_code == 500
        p1.refresh_from_db()
        assert p1.pago is False
        assert not HistoricoPagamento.objects.filter(fitid_ofx='FIT-M').exists()

    def test_parcela_pesquisada_fora_das_candidatas_pode_ser_escolhida(self, client, ambigua):
        from core.models import LogAuditoria
        outra = _parcela(ambigua['contrato'], date(2027, 2, 10))

        resp = _confirmar(client, ambigua['item']['token_escolha'], outra.pk)

        assert resp.status_code == 200
        outra.refresh_from_db()
        assert outra.pago is True
        log = LogAuditoria.objects.get(entidade='Parcela', entidade_pk=outra.pk)
        assert 'escolhida pela pesquisa' in log.descricao

    def test_pendente_e_sugerida_tambem_recebem_token(self, client, cenario_tenant):
        user, propria, _ = cenario_tenant
        _parcela(_contrato(propria), date(2026, 3, 10))
        client.force_login(user)
        dados = _upload(client, [
            _tx('1000.00', data=date(2026, 3, 12), fitid='T1'),
            _tx('4321.00', data=date(2026, 3, 12), fitid='T2'),
        ], propria).json()

        sugerida, pendente = dados['resultados']
        assert sugerida['confianca'] == 'SUGERIDA' and sugerida['token_escolha']
        assert pendente['confianca'] == 'NAO_ENCONTRADA' and pendente['token_escolha']


@pytest.mark.django_db
class TestOFXPesquisaParcelas:

    def test_pesquisa_so_na_imobiliaria_do_usuario(self, client, cenario_tenant):
        user, propria, alheia = cenario_tenant
        minha = _parcela(_contrato(propria), date(2026, 3, 10))
        de_fora = _parcela(_contrato(alheia), date(2026, 3, 10))
        client.force_login(user)

        resp = client.get(reverse('financeiro:ofx_buscar_parcelas'),
                          {'imobiliaria_id': propria.pk, 'q': 'CTR'})

        assert resp.status_code == 200
        ids = {p['id'] for p in resp.json()['parcelas']}
        assert minha.pk in ids
        assert de_fora.pk not in ids

    def test_pesquisa_em_imobiliaria_de_outro_tenant_retorna_404(self, client, cenario_tenant):
        user, _, alheia = cenario_tenant
        _parcela(_contrato(alheia), date(2026, 3, 10))
        client.force_login(user)

        resp = client.get(reverse('financeiro:ofx_buscar_parcelas'),
                          {'imobiliaria_id': alheia.pk, 'q': 'CTR'})

        assert resp.status_code == 404

    def test_pesquisa_por_contrato_traz_so_parcelas_em_aberto(self, client, cenario_tenant):
        user, propria, _ = cenario_tenant
        contrato = _contrato(propria)
        aberta = _parcela(contrato, date(2026, 3, 10))
        paga = _parcela(contrato, date(2026, 4, 10))
        paga.registrar_pagamento(valor_pago=Decimal('1000.00'), data_pagamento=date(2026, 4, 10))
        client.force_login(user)

        resp = client.get(reverse('financeiro:ofx_buscar_parcelas'),
                          {'imobiliaria_id': propria.pk, 'q': contrato.numero_contrato})

        ids = {p['id'] for p in resp.json()['parcelas']}
        assert aberta.pk in ids
        assert paga.pk not in ids
