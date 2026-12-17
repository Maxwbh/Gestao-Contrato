"""
HU-05 — Prévia de reajuste (Revisão de UX, entrega 1) e bug 47.

- impacto consolidado (soma antes, soma depois, acréscimo total);
- explicação de piso e teto;
- sinalização de percentual alterado manualmente;
- boletos que a aplicação cancelará;
- prévia e cancelamento não gravam nada; aplicar grava o que a prévia mostrou;
- bug 47: a grade de pendentes usa a mesma regra da prévia (Price, piso 0)
  e a prévia não mostra "+" em diferença negativa.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from dateutil.relativedelta import relativedelta
from django.urls import reverse

from contratos.models import IndiceReajuste, TabelaJurosContrato
from financeiro.models import Parcela, Reajuste, StatusBoleto
from tests.fixtures.factories import ContratoFactory, SuperUserFactory


@pytest.fixture
def client_admin(client, db):
    client.force_login(SuperUserFactory())
    return client


def _contrato_ciclo2(**extra):
    """48 parcelas; ciclo 1 pago e 36 parcelas de R$ 1.000 em aberto (ciclo 2 pendente)."""
    inicio = date.today() - relativedelta(months=12)
    contrato = ContratoFactory(
        data_contrato=inicio,
        data_primeiro_vencimento=inicio + relativedelta(months=1),
        numero_parcelas=48,
        prazo_reajuste_meses=12,
        **extra,
    )
    TabelaJurosContrato.objects.filter(contrato=contrato).delete()
    contrato.parcelas.filter(numero_parcela__lte=12).update(pago=True)
    contrato.parcelas.filter(numero_parcela__gt=12).update(
        valor_atual=Decimal('1000.00'), status_boleto=StatusBoleto.NAO_GERADO, nosso_numero='')
    assert Reajuste.calcular_ciclo_pendente(contrato) == 2
    return contrato


def _indice(valor):
    return patch.object(IndiceReajuste, 'get_acumulado_periodo', return_value=Decimal(valor))


def _url(contrato, **params):
    url = reverse('financeiro:aplicar_reajuste', kwargs={'contrato_id': contrato.pk})
    if params:
        url += '?' + '&'.join(f'{k}={v}' for k, v in params.items())
    return url


def _valores(contrato):
    return list(contrato.parcelas.filter(numero_parcela__gt=12)
                .order_by('numero_parcela').values_list('valor_atual', flat=True))


@pytest.mark.django_db
class TestImpactoConsolidado:

    def test_36_parcelas_a_4_5_porcento(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('4.5'):
            r = client_admin.get(_url(contrato))
        assert r.status_code == 200
        impacto = r.context['impacto']
        assert impacto['parcelas']['rotulo'] == 'Acréscimo'
        assert impacto['parcelas']['valor'] == Decimal('1620.00')
        assert impacto['valor_unico'] == Decimal('1045.00')
        html = r.content.decode()
        assert 'Acréscimo total' in html
        assert 'R$ 1.620,00' in html
        assert 'R$ 36.000,00' in html and 'R$ 37.620,00' in html
        assert 'Cancelar e manter os valores atuais' in html

    def test_modal_mostra_o_mesmo_impacto(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('4.5'):
            r = client_admin.get(_url(contrato, modal=1))
        html = r.content.decode()
        assert 'R$ 1.620,00' in html
        assert 'Aplicar reajuste de 4,5000% em 36 parcelas' in html

    def test_previa_de_5_porcento_nao_grava(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('5'):
            r = client_admin.get(_url(contrato))
            client_admin.get(_url(contrato, modal=1))
            client_admin.get(reverse('financeiro:preview_reajuste',
                                     kwargs={'contrato_id': contrato.pk}))
        assert r.context['preview']['parcelas'][0]['valor_novo'] == Decimal('1050.00')
        assert not Reajuste.objects.filter(contrato=contrato).exists()
        assert set(_valores(contrato)) == {Decimal('1000.00')}

    def test_aplicar_grava_os_valores_da_previa(self, client_admin):
        contrato = _contrato_ciclo2()
        contrato.parcelas.filter(numero_parcela=14).update(valor_atual=Decimal('1234.56'))
        with _indice('4.5'):
            previa = client_admin.get(_url(contrato, desconto_percentual='0.5')).context['preview']
            r = client_admin.post(_url(contrato), {
                'ciclo': 2, 'desconto_percentual': '0.5', 'desconto_valor': ''})
        assert r.status_code == 302
        assert _valores(contrato) == [p['valor_novo'] for p in previa['parcelas']]
        reajuste = Reajuste.objects.get(contrato=contrato, ciclo=2)
        assert reajuste.percentual == previa['percentual_final'] == Decimal('4.0')


@pytest.mark.django_db
class TestPisoTetoEAjusteManual:

    def test_piso_zero_e_explicado(self, client_admin):
        contrato = _contrato_ciclo2(reajuste_piso=Decimal('0'))
        with _indice('-1.2'):
            r = client_admin.get(_url(contrato))
        preview = r.context['preview']
        assert preview['percentual_final'] == Decimal('0')
        assert preview['piso_ativado'] is True
        html = r.content.decode()
        assert 'Piso aplicado' in html
        assert 'ficou abaixo do piso do contrato' in html

    def test_teto_e_limites_do_contrato(self, client_admin):
        contrato = _contrato_ciclo2(reajuste_teto=Decimal('3'))
        with _indice('4.5'):
            r = client_admin.get(_url(contrato))
        html = r.content.decode()
        assert r.context['preview']['percentual_final'] == Decimal('3')
        assert 'Teto aplicado' in html
        assert 'sem piso' in html

    def test_alteracao_manual_e_sinalizada(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('4.5'):
            r = client_admin.get(_url(contrato, desconto_percentual='1'))
        comp = r.context['composicao']
        assert comp['percentual_mudou'] is True
        assert comp['percentual_sem_ajuste'] == Decimal('4.5')
        assert comp['ajuste_pp'] == {'tipo': 'desconto', 'valor': Decimal('1')}
        assert r.context['preview']['percentual_final'] == Decimal('3.5')
        assert 'Alterado manualmente em relação ao índice' in r.content.decode()

    def test_sem_ajuste_nao_sinaliza(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('4.5'):
            r = client_admin.get(_url(contrato))
        assert r.context['composicao']['percentual_mudou'] is False
        assert 'Alterado manualmente' not in r.content.decode()


@pytest.mark.django_db
class TestBoletosAfetados:

    def test_lista_e_cancela_os_mesmos_boletos(self, client_admin):
        contrato = _contrato_ciclo2()
        contrato.parcelas.filter(numero_parcela=13).update(
            status_boleto=StatusBoleto.GERADO, nosso_numero='00013')
        contrato.parcelas.filter(numero_parcela=14).update(
            status_boleto=StatusBoleto.CANCELADO, nosso_numero='00014')
        with _indice('4.5'):
            r = client_admin.get(_url(contrato))
            listados = [b['numero_parcela'] for b in r.context['preview']['boletos_a_cancelar']]
            assert listados == [13]
            assert 'Boletos que serão cancelados: 1' in r.content.decode()
            client_admin.post(_url(contrato), {'ciclo': 2})
        cancelados = set(contrato.parcelas.filter(
            motivo_rejeicao__startswith='Cancelado — reajuste').values_list('numero_parcela', flat=True))
        assert cancelados == {13}


@pytest.mark.django_db
class TestBug47GradeIgualAPrevia:

    def _item_da_grade(self, client, contrato):
        r = client.get(reverse('financeiro:reajustes_pendentes'))
        for grupo in r.context['pendentes_agrupados']:
            for item in grupo['contratos']:
                if item['contrato'].pk == contrato.pk:
                    return item
        raise AssertionError('contrato não está na grade')

    def test_piso_zero_limita_na_grade(self, client_admin):
        contrato = _contrato_ciclo2(reajuste_piso=Decimal('0'))
        with _indice('-1.2'):
            item = self._item_da_grade(client_admin, contrato)
            preview = Reajuste.preview_reajuste(contrato, 2)
        assert item['percentual'] == preview['percentual_final'] == Decimal('0')
        assert item['prestacao_nova'] == Decimal('1000.00')

    def test_price_nao_soma_juros_da_tabela_ao_indice(self, client_admin):
        contrato = _contrato_ciclo2()
        TabelaJurosContrato.objects.create(
            contrato=contrato, ciclo_inicio=2, ciclo_fim=None, juros_mensal=Decimal('1.0000'))
        with _indice('4.5'):
            item = self._item_da_grade(client_admin, contrato)
            preview = Reajuste.preview_reajuste(contrato, 2)
        assert preview['tipo_calculo'] == 'TABELA_PRICE'
        assert item['percentual'] == preview['percentual_final'] == Decimal('4.5')
        assert item['prestacao_nova'] == preview['parcelas'][0]['valor_novo']
        assert item['prestacao_nova'] is not None

    def test_diferenca_negativa_sem_sinal_de_mais(self, client_admin):
        contrato = _contrato_ciclo2()
        with _indice('-2'):
            r = client_admin.get(_url(contrato))
            r_modal = client_admin.get(_url(contrato, modal=1))
        assert r.context['impacto']['parcelas']['rotulo'] == 'Redução'
        for resp in (r, r_modal):
            html = resp.content.decode()
            assert '+R$ -' not in html
            assert '+-' not in html
        assert 'Redução total' in r.content.decode()
