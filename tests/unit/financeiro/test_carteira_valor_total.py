"""
Decisão 7 (HU-26, RN-04): na carteira em aberto, o valor vencido e as faixas
de "Tempo de atraso" usam o valor total devido — valor atual + juros + multa
até a data de corte —, pelo mesmo cálculo do registro de pagamento. "A vencer"
continua com o valor da parcela.
"""
import csv
import io
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from tests.fixtures.factories import ContratoFactory, ParcelaFactory, SuperUserFactory


@pytest.fixture
def cliente(client, db):
    client.force_login(SuperUserFactory())
    return client


@pytest.fixture
def contrato(db):
    c = ContratoFactory(percentual_juros_mora=Decimal('1.00'),
                        percentual_multa=Decimal('2.00'))
    c.parcelas.all().delete()
    return c


def _titulo(contrato, vencimento, valor):
    from financeiro.models import StatusBoleto
    return ParcelaFactory(
        contrato=contrato, data_vencimento=vencimento,
        valor_original=Decimal(valor), valor_atual=Decimal(valor),
        status_boleto=StatusBoleto.GERADO,
    )


def _painel(cliente, contrato, **extra):
    hoje = timezone.localdate()
    r = cliente.get(reverse('financeiro:painel_conciliacao_saude'), {
        'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
        **extra,
    })
    assert r.status_code == 200
    return r


@pytest.mark.django_db
class TestCarteiraValorTotal:

    def test_vencida_ha_40_dias_soma_juros_e_multa(self, cliente, contrato):
        hoje = timezone.localdate()
        p = _titulo(contrato, hoje - timedelta(days=40), '1000.00')

        # Mesmo cálculo do pagamento (endpoint usado na tela de pagamento).
        enc = cliente.get(reverse('financeiro:api_calcular_encargos',
                                  kwargs={'hid': encode_id(p.pk)})).json()
        juros, multa = p.calcular_juros_multa(hoje)
        assert multa == Decimal('20.00')
        # Juros e multa arredondados a centavos, como no pagamento.
        from decimal import ROUND_HALF_UP
        cent = Decimal('0.01')
        esperado = (Decimal('1000.00') + juros.quantize(cent, rounding=ROUND_HALF_UP)
                    + multa.quantize(cent, rounding=ROUND_HALF_UP))
        assert float(esperado) == pytest.approx(enc['valor_total'], abs=0.005)
        assert esperado > Decimal('1000.00')

        ctx = _painel(cliente, contrato).context
        assert ctx['vencido_valor'] == esperado
        assert ctx['aging']['d31_60']['valor'] == esperado
        assert ctx['aging']['d31_60']['qtd'] == 1
        assert ctx['aging']['d1_30']['valor'] == 0

        vencidas = next(i for i in ctx['indicadores_carteira'] if i['titulo'] == 'Vencidas')
        assert f"valor com juros e multa até {hoje:%d/%m/%Y}" in vencidas['formula']

        # A linha da faixa mostra o mesmo valor somado.
        r = _painel(cliente, contrato, faixa='d31_60')
        (linha,) = r.context['pendencias']
        assert linha.total_devido == esperado

    def test_soma_das_faixas_e_igual_ao_vencido(self, cliente, contrato):
        from contratos.models import PrestacaoIntermediaria
        hoje = timezone.localdate()
        for d, v in ((1, '100.00'), (30, '250.00'), (31, '300.00'), (60, '410.00'),
                     (61, '520.00'), (200, '630.00')):
            _titulo(contrato, hoje - timedelta(days=d), v)
        _titulo(contrato, hoje + timedelta(days=5), '999.00')
        PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=1, mes_vencimento=1,
            valor=Decimal('5000.00'))

        ctx = _painel(cliente, contrato).context
        aging = ctx['aging']
        soma = sum(aging[f]['valor'] for f in ('d1_30', 'd31_60', 'd60_mais'))
        assert soma == ctx['vencido_valor']
        assert sum(aging[f]['qtd'] for f in ('d1_30', 'd31_60', 'd60_mais')) == ctx['vencido_qtd']
        assert ctx['vencido_valor'] > Decimal('100.00') + 250 + 300 + 410 + 520 + 630
        # A vencer continua pelo valor da parcela, sem encargos.
        assert aging['a_vencer']['valor'] == ctx['carteira_a_vencer']['valor']
        assert Decimal('999.00') <= aging['a_vencer']['valor']
        # Total da carteira = a vencer + vencidas com juros e multa.
        assert ctx['carteira_valor'] == ctx['carteira_a_vencer']['valor'] + ctx['vencido_valor']
        assert ctx['carteira_qtd'] == ctx['carteira_a_vencer']['qtd'] + ctx['vencido_qtd']

    def test_csv_tem_valor_atual_encargos_e_total(self, cliente, contrato):
        hoje = timezone.localdate()
        p = _titulo(contrato, hoje - timedelta(days=40), '1000.00')
        _titulo(contrato, hoje + timedelta(days=3), '500.00')
        juros, multa = p.calcular_juros_multa(hoje)

        r = _painel(cliente, contrato, formato='csv')
        linhas = list(csv.reader(io.StringIO(r.content.decode('utf-8-sig')), delimiter=';'))
        cab = linhas[0]
        assert cab[4:7] == ['Valor atual', 'Encargos (juros e multa)', 'Valor total']
        vencida, a_vencer = linhas[1], linhas[2]

        def br(v):
            return f'{v:.2f}'.replace('.', ',')
        assert vencida[4:7] == [br(Decimal('1000.00')), br(juros + multa),
                                br(Decimal('1000.00') + juros + multa)]
        assert a_vencer[4:7] == ['500,00', '0,00', '500,00']

    def test_carteira_grande_sem_consulta_por_parcela(self, cliente, contrato,
                                                      django_assert_max_num_queries):
        from financeiro.models import Parcela, StatusBoleto
        hoje = timezone.localdate()
        Parcela.objects.bulk_create([
            Parcela(contrato=contrato, numero_parcela=1000 + i,
                    data_vencimento=hoje - timedelta(days=1 + i % 90),
                    valor_original=Decimal('100.00'), valor_atual=Decimal('100.00'),
                    status_boleto=StatusBoleto.GERADO)
            for i in range(300)
        ])
        from financeiro.views import _carteira_em_aberto
        from core.models import Imobiliaria
        carteira = _carteira_em_aberto(Imobiliaria.objects.all(), contrato.imobiliaria_id, hoje)
        with django_assert_max_num_queries(2):
            res = carteira.vencidas_com_encargos()
        assert res['vencidas']['qtd'] == 300
