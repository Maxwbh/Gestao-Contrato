"""
D32 (HU-18) — valor vencido atualizado, com composição.

- Um cálculo só (`financeiro.services.valor_atualizado`): principal em aberto +
  multa + juros, cada um em centavos (meio para cima) por parcela, com a data
  de referência passada por quem chama.
- Exemplo da decisão: principal 100.000, multa 2.000, juros 1.500 → 103.500.
- Painel, listagem de parcelas e portal do comprador mostram o mesmo número
  para o mesmo conjunto de parcelas.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from financeiro.models import Parcela, StatusBoleto
from financeiro.services.valor_atualizado import (
    ValorAtualizado,
    centavos,
    encargos_em_centavos,
    principal_em_aberto,
    valor_atualizado,
    valor_atualizado_parcela,
)
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    CompradorFactory,
    ContratoFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)

REF = date(2026, 12, 17)


def _contrato(**kw):
    contrato = ContratoFactory(**kw)
    contrato.parcelas.all().delete()
    return contrato


def _parcela(contrato, n, venc, valor, **kw):
    return ParcelaFactory(contrato=contrato, numero_parcela=n, data_vencimento=venc,
                          valor_original=Decimal(valor), valor_atual=Decimal(valor), **kw)


@pytest.mark.django_db
class TestCalculo:

    def test_exemplo_da_decisao(self):
        """100.000 de principal, multa 2% e juros 1% a.m. por 45 dias → 103.500."""
        c = _contrato(percentual_multa=Decimal('2.00'), percentual_juros_mora=Decimal('1.00'))
        p = _parcela(c, 1, REF - timedelta(days=45), '100000.00')
        va = valor_atualizado_parcela(p, REF)
        assert va.principal == Decimal('100000.00')
        assert va.multa == Decimal('2000.00')
        assert va.juros == Decimal('1500.00')
        assert va.encargos == Decimal('3500.00')
        assert va.total == Decimal('103500.00')
        assert va.data_referencia == REF
        assert va.quantidade == 1

    def test_exemplo_da_decisao_com_calculo_simulado(self):
        """Juros e multa vêm de `calcular_juros_multa(data_ref)`, sem regra própria."""
        p = Parcela(valor_atual=Decimal('100000.00'), data_vencimento=REF - timedelta(days=1),
                    pago=False)
        with mock.patch.object(Parcela, 'calcular_juros_multa',
                               return_value=(Decimal('1500'), Decimal('2000'))) as calc:
            va = valor_atualizado_parcela(p, REF)
        calc.assert_called_once_with(REF)
        assert (va.principal, va.multa, va.juros, va.total) == (
            Decimal('100000.00'), Decimal('2000.00'), Decimal('1500.00'), Decimal('103500.00'))

    def test_arredonda_meio_para_cima_por_parcela(self):
        p = Parcela(valor_atual=Decimal('100.25'), data_vencimento=REF, pago=False)
        with mock.patch.object(Parcela, 'calcular_juros_multa',
                               return_value=(Decimal('0.125'), Decimal('2.005'))):
            va = valor_atualizado_parcela(p, REF)
        # meio para cima (ROUND_HALF_EVEN daria 0,12 e 2,00)
        assert va.juros == Decimal('0.13')
        assert va.multa == Decimal('2.01')
        assert va.total == Decimal('102.39')

    def test_conjunto_soma_os_valores_ja_arredondados(self):
        """3 × 333,33 com 1 dia de atraso: multa 6,6666 → 6,67 em cada parcela."""
        c = _contrato(percentual_multa=Decimal('2.00'), percentual_juros_mora=Decimal('1.00'))
        ps = [_parcela(c, n, REF - timedelta(days=1), '333.33') for n in (1, 2, 3)]
        total = valor_atualizado(ps, REF)
        assert total.quantidade == 3
        assert total.principal == Decimal('999.99')
        assert total.multa == Decimal('20.01')  # e não 19,9998 → 20,00
        assert total.juros == Decimal('0.33')   # 0,1111 → 0,11 por parcela
        assert total.total == Decimal('1020.33')

    def test_igual_ao_helper_da_carteira(self):
        """Mesmo número do `_encargos_em_centavos` da carteira (entrega 2)."""
        c = _contrato(percentual_multa=Decimal('2.00'), percentual_juros_mora=Decimal('1.00'))
        p = _parcela(c, 1, REF - timedelta(days=17), '1234.57')
        juros, multa = p.calcular_juros_multa(REF)
        assert encargos_em_centavos(p, REF) == centavos(juros) + centavos(multa)

    def test_a_vencer_e_vence_hoje_sem_encargos(self):
        c = _contrato()
        for venc in (REF, REF + timedelta(days=3)):
            va = valor_atualizado_parcela(_parcela(c, venc.day, venc, '500.00'), REF)
            assert (va.multa, va.juros, va.total) == (Decimal('0.00'), Decimal('0.00'),
                                                       Decimal('500.00'))

    def test_parcela_paga_nao_tem_valor_em_aberto(self):
        c = _contrato()
        p = _parcela(c, 1, REF - timedelta(days=40), '800.00', pago=True,
                     valor_pago=Decimal('820.00'), data_pagamento=REF - timedelta(days=2))
        assert principal_em_aberto(p) == Decimal('0.00')
        assert valor_atualizado_parcela(p, REF).total == Decimal('0.00')
        assert valor_atualizado_parcela(p, REF).quantidade == 0

    def test_data_de_referencia_obrigatoria(self):
        p = Parcela(valor_atual=Decimal('1.00'), data_vencimento=REF, pago=False)
        with pytest.raises(ValueError):
            valor_atualizado_parcela(p, None)

    def test_nao_soma_datas_diferentes(self):
        with pytest.raises(ValueError):
            ValorAtualizado(data_referencia=REF) + ValorAtualizado(data_referencia=REF - timedelta(days=1))


# ── Consistência entre telas ─────────────────────────────────────────────────

@pytest.fixture
def cenario(db, client):
    """
    Um comprador com um contrato na imobiliária do operador: duas parcelas
    vencidas (boleto emitido), uma a vencer e uma paga.
    """
    cache.clear()
    operador = UserFactory(is_staff=False, is_superuser=False)
    imob = AcessoUsuarioFactory(usuario=operador).imobiliaria
    comprador = CompradorFactory()
    contrato = _contrato(imovel=ImovelFactory(imobiliaria=imob), comprador=comprador,
                         percentual_multa=Decimal('2.00'),
                         percentual_juros_mora=Decimal('1.00'))
    hoje = timezone.localdate()

    def emitida(n, dias, valor, **kw):
        return _parcela(contrato, n, hoje + timedelta(days=dias), valor,
                        nosso_numero=f'NN{n}', status_boleto=StatusBoleto.GERADO, **kw)

    vencidas = [emitida(1, -45, '100000.00'), emitida(2, -7, '333.33')]
    emitida(3, 10, '500.00')
    emitida(4, -60, '900.00', pago=True, valor_pago=Decimal('900.00'),
            data_pagamento=hoje - timedelta(days=60))
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    yield {'operador': operador, 'imob': imob, 'acesso': acesso, 'hoje': hoje,
           'vencidas': vencidas}
    cache.clear()


@pytest.mark.django_db
class TestMesmoNumeroEmTodasAsTelas:

    def _esperado(self, cenario):
        return valor_atualizado(cenario['vencidas'], cenario['hoje'])

    def test_painel_mostra_total_atualizado_com_composicao(self, client, cenario):
        client.force_login(cenario['operador'])
        resp = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        assert resp.status_code == 200
        ind = {i['chave']: i for i in resp.context['indicadores']}['vencido_carteira']
        esperado = self._esperado(cenario)
        assert ind['valor'] == esperado.total
        assert ind['composicao'] == esperado
        # principal + multa + juros = total (exemplo da decisão + 333,33 × 7 dias)
        assert esperado.principal == Decimal('100333.33')
        assert esperado.multa == Decimal('2000.00') + Decimal('6.67')
        assert esperado.juros == Decimal('1500.00') + Decimal('0.78')
        html = resp.content.decode()
        assert 'Ver composição do valor' in html
        assert 'Total atualizado' in html
        assert f"Calculado para {cenario['hoje']:%d/%m/%Y}" in html
        assert 'Não inclui juros e multa' not in html
        assert 'Juros e multa não entram nesses valores' not in html

    def test_lista_de_vencidas_bate_com_o_painel(self, client, cenario):
        client.force_login(cenario['operador'])
        painel = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        ind = {i['chave']: i for i in painel.context['indicadores']}['vencido_carteira']
        lista = client.get(ind['link'])
        assert lista.status_code == 200
        assert lista.context['vencidas_atualizado'] == ind['composicao']
        assert lista.context['vencidas_atualizado'].total == ind['valor']
        # cada linha vencida traz o mesmo cálculo; a soma das linhas é o total
        linhas = [p for p in lista.context['parcelas'] if p.valor_atualizado]
        assert sum(p.valor_atualizado.total for p in linhas) == ind['valor']
        html = lista.content.decode()
        assert 'Valor atualizado das parcelas vencidas' in html
        assert 'Valor Atualizado' in html

    def test_portal_bate_com_o_painel(self, client, cenario):
        client.force_login(cenario['operador'])
        painel = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        total_painel = {i['chave']: i for i in painel.context['indicadores']}['vencido_carteira']['valor']

        client.force_login(cenario['acesso'].usuario)
        resp = client.get(reverse('portal_comprador:meus_boletos'), {'status': 'vencidos'})
        assert resp.status_code == 200
        parcelas = list(resp.context['parcelas'])
        assert len(parcelas) == 2
        assert sum(p.valor_atualizado.total for p in parcelas) == total_painel
        html = resp.content.decode()
        assert 'Ver composição do valor' in html
        assert 'R$ 103.500,00' in html

        inicio = client.get(reverse('portal_comprador:dashboard'))
        assert inicio.context['proxima_obrigacao'].valor_atualizado.total == Decimal('103500.00')

    def test_segunda_via_do_portal_usa_o_mesmo_calculo(self, client, cenario):
        client.force_login(cenario['acesso'].usuario)
        p = cenario['vencidas'][1]
        with mock.patch('portal_comprador.views._conta_da_segunda_via', return_value=object()):
            resp = client.post(reverse('portal_comprador:api_portal_segunda_via',args=[p.pk]))
        assert resp.status_code == 200, resp.content
        dados = resp.json()
        va = valor_atualizado_parcela(p, cenario['hoje'])
        assert Decimal(str(dados['valor_total'])) == va.total
        assert Decimal(str(dados['valor_multa'])) == va.multa
        assert Decimal(str(dados['valor_juros'])) == va.juros
