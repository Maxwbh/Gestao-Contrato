"""
HU-02 — comparação Tabela Price × SAC no simulador (passo 1) e na prévia
(passo 4) do assistente de contrato.

- Os valores mostrados vêm do mesmo cálculo que grava as parcelas: a prévia
  do passo 4 bate com as parcelas criadas ao salvar.
- Entrada, principal, 1ª e última prestação, juros estimados, total das
  prestações e desembolso total com entrada; ajuste final de centavos.
- Bug 48: o simulador do passo 1 lia campos com máscara de moeda com
  parseFloat ("R$ 350.000,00" → NaN) e nunca calculava.
"""
import json
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse

from contratos.models import Contrato, TipoAmortizacao
from contratos.services.comparativo_amortizacao import comparar_sistemas
from financeiro.models import TipoParcela
from tests.fixtures.factories import (
    CompradorFactory, ImobiliariaFactory, ImovelFactory, SuperUserFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


# ─── Cálculo ─────────────────────────────────────────────────────────────────

class TestComparativo:

    def test_cenario_funcional_80_mil_1_por_cento_7_parcelas(self):
        cmp = comparar_sistemas(Decimal('80000'), Decimal('20000'), Decimal('1'), 7)
        price, sac = cmp['por_sistema']['PRICE'], cmp['por_sistema']['SAC']

        for s in (price, sac):
            assert s['amortizacao_total'] == Decimal('80000.00')
            assert s['saldo_final'] == Decimal('0.00')
            assert s['total_prestacoes'] == Decimal('80000.00') + s['juros_total']
            assert s['desembolso_total'] == Decimal('20000') + s['total_prestacoes']
            assert sum(l['prestacao'] for l in s['tabela']) == s['total_prestacoes']
        assert price['juros_total'] == Decimal('3231.85')
        assert price['total_prestacoes'] == Decimal('83231.85')
        assert price['desembolso_total'] == Decimal('103231.85')
        assert sac['juros_total'] == Decimal('3200.00')
        assert sac['primeira'] > sac['ultima']

    def test_ajuste_final_de_centavos_e_marcado_na_ultima(self):
        # 100.000 / 3 sem juros: 33.333,33 × 2 + 33.333,34 na última.
        cmp = comparar_sistemas(Decimal('100000'), Decimal('0'), Decimal('0'), 3)
        for s in cmp['sistemas']:
            assert s['ajuste_final'] == Decimal('0.01')
            assert s['tabela'][-1]['ajuste'] == Decimal('0.01')
            assert 'ajuste' not in s['tabela'][0]
            assert s['ultima'] == Decimal('33333.34')
            assert s['saldo_final'] == Decimal('0.00')

    def test_intermediarias_entram_no_desembolso(self):
        cmp = comparar_sistemas(Decimal('100000'), Decimal('10000'), Decimal('0'), 10,
                                soma_intermediarias=Decimal('20000'), reduzem_pmt=True)
        price = cmp['por_sistema']['PRICE']
        assert price['amortizacao_total'] == Decimal('80000.00')
        assert price['desembolso_total'] == Decimal('110000.00')

    def test_sem_financiado_ou_parcelas_nao_calcula(self):
        assert comparar_sistemas(Decimal('0'), Decimal('0'), Decimal('1'), 10) is None
        assert comparar_sistemas(Decimal('1000'), Decimal('0'), Decimal('1'), 0) is None


# ─── Simulador do passo 1 (endpoint de prévia existente) ─────────────────────

class TestSimuladorPasso1:

    def test_endpoint_devolve_comparativo_price_e_sac(self, cliente):
        resp = cliente.get(reverse('contratos:wizard_preview_parcelas'), {
            'valor_total': '100000.00', 'valor_entrada': '20000.00',
            'numero_parcelas': '7', 'tipo_amortizacao': 'SAC',
            'juros': json.dumps([{'ciclo_inicio': 1, 'juros_mensal': '1'}]),
        })
        assert resp.status_code == 200
        cmp = resp.json()['comparativo']
        assert cmp['sistema_escolhido'] == 'SAC'
        price, sac = cmp['sistemas']
        assert price['sistema'] == 'PRICE' and sac['sistema'] == 'SAC'
        assert price['juros_total'] == '3231.85'
        assert price['total_prestacoes_fmt'] == 'R$ 83.231,85'
        assert price['desembolso_total_fmt'] == 'R$ 103.231,85'
        assert sac['juros_total'] == '3200.00'
        assert cmp['valor_entrada_fmt'] == 'R$ 20.000,00'

    def test_endpoint_sem_valor_financiado_nao_compara(self, cliente):
        resp = cliente.get(reverse('contratos:wizard_preview_parcelas'), {
            'valor_total': '1000', 'valor_entrada': '1000', 'numero_parcelas': '10'})
        assert resp.json()['comparativo'] is None

    def test_passo1_le_campos_com_mascara_e_usa_o_servidor(self, cliente):
        html = cliente.get(reverse('contratos:wizard', kwargs={'step': 'basico'})).content.decode()
        # Bug 48: nada de parseFloat sobre o valor mascarado do campo.
        assert "parseFloat(document.getElementById('id_valor_total')" not in html
        assert 'parseFloat(elTotal' not in html
        assert 'NumericMasks.paraNumero' in html
        assert reverse('contratos:wizard_preview_parcelas') in html
        assert 'Tabela Price × SAC' in html


@pytest.mark.skipif(not shutil.which('node'), reason='node indisponível')
class TestParaNumeroJs:
    """Bug 48: leitura de valores com máscara (numeric-masks.js)."""

    def _avaliar(self, valores):
        js = Path(settings.BASE_DIR, 'static', 'js', 'numeric-masks.js').read_text()
        script = (
            'var window = {}; var document = {readyState: "complete",'
            ' querySelectorAll: function () { return []; }};\n'
            + js +
            '\nprocess.stdout.write(JSON.stringify(%s.map(function (v) {'
            ' var n = window.NumericMasks.paraNumero(v); return isNaN(n) ? null : n; })));'
            % json.dumps(valores)
        )
        saida = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=30)
        assert saida.returncode == 0, saida.stderr
        return json.loads(saida.stdout)

    def test_valores_mascarados_e_crus(self):
        valores = ['R$ 350.000,00', 'R$ 1.234,56', '1.200', '0,70 %', '350000.00', '0.70', '120', '', 'abc']
        assert self._avaliar(valores) == [350000, 1234.56, 1200, 0.7, 350000, 0.7, 120, None, None]


# ─── Prévia do passo 4 ───────────────────────────────────────────────────────

def _sessao_wizard(cliente, tipo=TipoAmortizacao.PRICE, n=7, taxa='1.0000'):
    imob = ImobiliariaFactory()
    imovel = ImovelFactory(imobiliaria=imob)
    comprador = CompradorFactory()
    s = cliente.session
    s['wizard_contrato'] = {
        'basico': {
            'imobiliaria': imob.pk, 'imovel': imovel.pk, 'comprador': comprador.pk,
            'numero_contrato': 'CTR-HU02-0001',
            'data_contrato': date(2026, 1, 10).isoformat(),
            'data_primeiro_vencimento': date(2026, 2, 10).isoformat(),
            'valor_total': '100000.00', 'valor_entrada': '20000.00',
            'numero_parcelas': n, 'dia_vencimento': 10,
            'tipo_amortizacao': tipo, 'tipo_correcao': 'IPCA', 'prazo_reajuste_meses': 12,
        },
        'juros': [{'ciclo_inicio': 1, 'ciclo_fim': None, 'juros_mensal': taxa, 'observacoes': ''}],
        'intermediarias_lista': [],
    }
    s.save()


class TestPreviaPasso4:

    @pytest.mark.parametrize('tipo', [TipoAmortizacao.PRICE, TipoAmortizacao.SAC])
    def test_previa_bate_com_as_parcelas_gravadas(self, cliente, tipo):
        _sessao_wizard(cliente, tipo=tipo)
        resp = cliente.get(reverse('contratos:wizard', kwargs={'step': 'preview'}))
        assert resp.status_code == 200
        cmp = resp.context['resumo']['comparativo']
        escolhido = cmp['por_sistema'][tipo]

        resp = cliente.post(reverse('contratos:wizard', kwargs={'step': 'salvar'}))
        assert resp.status_code == 302
        contrato = Contrato.objects.get(numero_contrato='CTR-HU02-0001')
        parcelas = list(contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL)
                        .order_by('numero_parcela'))

        assert len(parcelas) == 7
        assert [p.valor_atual for p in parcelas] == [l['prestacao'] for l in escolhido['tabela']]
        assert parcelas[0].valor_atual == escolhido['primeira']
        assert parcelas[-1].valor_atual == escolhido['ultima']
        assert sum(p.valor_atual for p in parcelas) == escolhido['total_prestacoes']
        assert sum(p.juros_embutido for p in parcelas) == escolhido['juros_total']
        assert sum(p.amortizacao for p in parcelas) == Decimal('80000.00')

    def test_previa_mostra_totais_e_evolucao_do_saldo(self, cliente):
        _sessao_wizard(cliente, tipo=TipoAmortizacao.PRICE)
        resp = cliente.get(reverse('contratos:wizard', kwargs={'step': 'preview'}))
        html = resp.content.decode()
        resumo = resp.context['resumo']
        price = resumo['comparativo']['por_sistema']['PRICE']

        assert 'Tabela Price × SAC' in html
        for rotulo in ('Entrada', 'Principal das prestações', '1ª prestação', 'Última prestação',
                       'Juros estimados', 'Total das prestações', 'Desembolso total com entrada'):
            assert rotulo in html, rotulo
        assert 'R$ 83.231,85' in html and 'R$ 103.231,85' in html
        assert 'Evolução do saldo' in html and '<details' in html
        assert 'escolhido neste contrato' in html
        # Price: a última prestação inclui o ajuste de centavos (antes era igual à 1ª).
        assert resumo['pmt_ultimo'] == price['ultima']
        if price['ajuste_final']:
            assert 'ajuste final de centavos' in html
        assert 'PMT Ciclo 1' not in html

    def test_previa_destaca_ajuste_de_centavos(self, cliente):
        _sessao_wizard(cliente, n=3, taxa='0.0000')
        s = cliente.session
        s['wizard_contrato']['basico']['valor_total'] = '120000.00'
        s.save()  # financiado 100.000 em 3x: ajuste de R$ 0,01 na última
        html = cliente.get(reverse('contratos:wizard', kwargs={'step': 'preview'})).content.decode()
        assert 'ajuste final de centavos: R$ 0,01' in html
        assert 'inclui ajuste de R$ 0,01' in html

    def test_aviso_quando_taxa_muda_em_ciclos_seguintes(self, cliente):
        _sessao_wizard(cliente, taxa='0.0000')
        s = cliente.session
        s['wizard_contrato']['juros'].append(
            {'ciclo_inicio': 2, 'ciclo_fim': None, 'juros_mensal': '0.8000', 'observacoes': ''})
        s.save()
        resp = cliente.get(reverse('contratos:wizard', kwargs={'step': 'preview'}))
        assert resp.context['resumo']['taxas_outros_ciclos'] == [Decimal('0.8000')]
        assert 'outra taxa em ciclos seguintes' in resp.content.decode()
