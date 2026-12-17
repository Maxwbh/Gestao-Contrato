"""
HU-10 — Revisão de UX (entrega 1): resultado da importação OFX agrupado,
candidatos comparados lado a lado e simulação distinta da baixa efetiva.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from financeiro.models import HistoricoPagamento
from financeiro.services.ofx_service import OFXTransaction
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    HistoricoPagamentoFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)

PARSE = 'financeiro.services.ofx_service._parse_via_brcobranca'


def _tx(valor, data, fitid, memo='', nosso_numero_extraido=None, tipo='CREDIT'):
    tx = OFXTransaction()
    tx.tipo = tipo
    tx.valor = Decimal(valor)
    tx.data = data
    tx.memo = memo
    tx.fitid = fitid
    tx.nosso_numero_extraido = nosso_numero_extraido
    return tx


def _parcela(contrato, vencimento, valor='1000.00', **kw):
    return ParcelaFactory(contrato=contrato, data_vencimento=vencimento,
                          valor_original=Decimal(valor), valor_atual=Decimal(valor), **kw)


def _upload(client, transacoes, imobiliaria, dry_run=''):
    arquivo = SimpleUploadedFile('extrato.ofx', b'OFXHEADER:100', content_type='application/x-ofx')
    with patch(PARSE, return_value=transacoes):
        return client.post(reverse('financeiro:upload_ofx'), {
            'arquivo_ofx': arquivo, 'imobiliaria_id': str(imobiliaria.pk), 'dry_run': dry_run,
        })


@pytest.fixture
def cenario(client, db):
    acesso = AcessoUsuarioFactory(usuario=UserFactory())
    imob = acesso.imobiliaria
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
    client.force_login(acesso.usuario)
    parcelas = {
        'identificada': _parcela(contrato, date(2026, 3, 10), nosso_numero='0000044444'),
        'divergente': _parcela(contrato, date(2026, 4, 10), nosso_numero='0000055555'),
        'amb1': _parcela(contrato, date(2026, 5, 8), valor='700.00'),
        'amb2': _parcela(contrato, date(2026, 5, 13), valor='700.00'),
    }
    ja_importada = _parcela(contrato, date(2026, 6, 10), valor='900.00')
    HistoricoPagamentoFactory(parcela=ja_importada, fitid_ofx='G-DUP')
    transacoes = [
        _tx('1000.00', date(2026, 3, 10), 'G-ID', nosso_numero_extraido='0000044444'),
        _tx('1234.00', date(2026, 4, 10), 'G-DIV', nosso_numero_extraido='0000055555'),
        _tx('700.00', date(2026, 5, 10), 'G-AMB'),
        _tx('4321.00', date(2026, 5, 10), 'G-SEM'),
        _tx('900.00', date(2026, 6, 10), 'G-DUP'),
        _tx('-50.00', date(2026, 6, 11), 'G-DEB', tipo='DEBIT'),
    ]
    return {'imob': imob, 'user': acesso.usuario, 'parcelas': parcelas, 'transacoes': transacoes}


GRUPOS_ESPERADOS = {
    'G-ID': 'IDENTIFICADO',
    'G-DIV': 'DIVERGENTE',
    'G-AMB': 'CONFERENCIA',
    'G-SEM': 'SEM_CORRESPONDENCIA',
    'G-DUP': 'JA_REGISTRADO',
    'G-DEB': 'DEBITO',
}


@pytest.mark.django_db
class TestGrupos:

    @pytest.mark.parametrize('dry_run', ['', '1'])
    def test_cada_transacao_cai_no_seu_grupo(self, client, cenario, dry_run):
        dados = _upload(client, cenario['transacoes'], cenario['imob'], dry_run=dry_run).json()

        assert {r['fitid']: r['grupo'] for r in dados['resultados']} == GRUPOS_ESPERADOS
        assert dados['grupos'] == {
            'IDENTIFICADO': 1, 'CONFERENCIA': 1, 'DIVERGENTE': 1,
            'SEM_CORRESPONDENCIA': 1, 'JA_REGISTRADO': 1, 'DEBITO': 1,
        }
        assert dados['grupos_rotulos']['CONFERENCIA'] == 'Conferência necessária'

    def test_ambigua_mantem_as_duas_parcelas_abertas(self, client, cenario):
        _upload(client, cenario['transacoes'], cenario['imob'])
        p = cenario['parcelas']
        for chave in ('amb1', 'amb2', 'divergente'):
            p[chave].refresh_from_db()
            assert p[chave].pago is False
        p['identificada'].refresh_from_db()
        assert p['identificada'].pago is True

    def test_simulacao_nao_grava_nenhuma_baixa(self, client, cenario):
        dados = _upload(client, cenario['transacoes'], cenario['imob'], dry_run='1').json()
        assert dados['dry_run'] is True
        identificado = next(r for r in dados['resultados'] if r['grupo'] == 'IDENTIFICADO')
        assert identificado['simulada'] is True
        cenario['parcelas']['identificada'].refresh_from_db()
        assert cenario['parcelas']['identificada'].pago is False
        assert not HistoricoPagamento.objects.filter(fitid_ofx='G-ID').exists()


@pytest.mark.django_db
class TestComparacaoDeCandidatos:

    def test_candidatas_trazem_diferenca_de_dias_e_de_valor(self, client, cenario):
        dados = _upload(client, cenario['transacoes'], cenario['imob']).json()
        amb = next(r for r in dados['resultados'] if r['fitid'] == 'G-AMB')
        linhas = {c['id']: c for c in amb['candidatas']}
        a1 = linhas[cenario['parcelas']['amb1'].pk]
        a2 = linhas[cenario['parcelas']['amb2'].pk]
        # crédito em 10/05: 2 dias depois de 08/05 e 3 dias antes de 13/05
        assert (a1['dif_dias'], a2['dif_dias']) == (2, -3)
        assert Decimal(a1['dif_valor']) == Decimal('0')
        assert a1['comprador'] and a1['numero_contrato'] and a1['vencimento'] == '2026-05-08'

        div = next(r for r in dados['resultados'] if r['fitid'] == 'G-DIV')
        assert Decimal(div['candidatas'][0]['dif_valor']) == Decimal('234.00')

    def test_pesquisa_com_token_compara_com_o_credito(self, client, cenario):
        dados = _upload(client, cenario['transacoes'], cenario['imob']).json()
        amb = next(r for r in dados['resultados'] if r['fitid'] == 'G-AMB')
        url = reverse('financeiro:ofx_buscar_parcelas')
        filtro = {'imobiliaria_id': cenario['imob'].pk,
                  'q': cenario['parcelas']['amb1'].contrato.numero_contrato}

        com_token = client.get(url, {**filtro, 'token': amb['token_escolha']}).json()
        sem_token = client.get(url, filtro).json()

        p = next(x for x in com_token['parcelas'] if x['id'] == cenario['parcelas']['amb2'].pk)
        assert p['dif_dias'] == -3
        assert Decimal(p['dif_valor']) == Decimal('0')
        assert all(x['dif_dias'] is None for x in sem_token['parcelas'])

    def test_token_de_outro_usuario_nao_revela_o_credito(self, client, cenario):
        dados = _upload(client, cenario['transacoes'], cenario['imob']).json()
        token = next(r for r in dados['resultados'] if r['fitid'] == 'G-AMB')['token_escolha']
        outro = AcessoUsuarioFactory(usuario=UserFactory(), imobiliaria=cenario['imob'],
                                     contabilidade=cenario['imob'].contabilidade).usuario
        client.force_login(outro)
        resp = client.get(reverse('financeiro:ofx_buscar_parcelas'), {
            'imobiliaria_id': cenario['imob'].pk, 'q': 'CTR', 'token': token}).json()
        assert all(x['dif_dias'] is None and x['dif_valor'] is None for x in resp['parcelas'])


@pytest.mark.django_db
class TestTelaDistingueSimulacao:

    def test_pagina_tem_titulos_e_botoes_distintos(self, client, cenario):
        html = client.get(reverse('financeiro:upload_ofx')).content.decode()
        assert 'Simular importação (não baixa parcelas)' in html
        assert 'Importar e baixar parcelas identificadas' in html
        assert 'Simulação da importação' in html
        assert 'Isto foi uma simulação.' in html
        for grupo in ('Identificado', 'Conferência necessária', 'Divergente',
                      'Sem correspondência', 'Já registrado'):
            assert grupo in html
        assert 'Diferença de dias' in html and 'Diferença de valor' in html
