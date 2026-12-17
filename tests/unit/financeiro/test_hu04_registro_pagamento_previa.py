"""
HU-04 — registro de pagamento com prévia (Revisão de UX, entrega 1).

- A composição (valor original, juros, multa, desconto, total devido) vem do
  servidor e é a mesma que será gravada.
- A diferença entre o valor informado e o total devido aparece antes de gravar.
- Se o total mudar entre a prévia e a gravação, nada é gravado e a tela pede
  nova confirmação.
- Depois de gravar, abre o recibo com o saldo do contrato.
- Bug 15 (parte): a data padrão não é futura, então o pagamento antecipado
  pelo envio padrão do formulário é aceito.
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from financeiro.models import HistoricoPagamento, Parcela
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
    ParcelaFactory, SuperUserFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


def _contrato(**kw):
    return ContratoFactory(**kw)


def _parcela_vencida(dias=30, **kw):
    """Parcela de R$ 1.000 vencida há `dias` dias; juros 1% a.m. e multa 1,5%."""
    contrato = _contrato(percentual_juros_mora=Decimal('1.00'), percentual_multa=Decimal('1.50'))
    hoje = timezone.localdate()
    return ParcelaFactory(contrato=contrato, valor_original=Decimal('1000.00'),
                          valor_atual=Decimal('1000.00'),
                          data_vencimento=hoje - timedelta(days=dias), **kw)


def _url(parcela):
    return reverse('financeiro:registrar_pagamento', args=[encode_id(parcela.pk)])


def _url_previa(parcela):
    return reverse('financeiro:api_calcular_encargos', args=[encode_id(parcela.pk)])


class TestComposicaoEPrevia:

    def test_previa_mostra_composicao_e_diferenca(self, cliente):
        parcela = _parcela_vencida(dias=30)
        hoje = timezone.localdate()

        resp = cliente.get(_url_previa(parcela), {'data': hoje.isoformat(), 'valor': '1000.00'})

        dados = resp.json()
        # 30 dias: juros 1% (R$ 10,00) + multa 1,5% (R$ 15,00) = R$ 1.025,00
        assert dados['juros'] == 10.0
        assert dados['multa'] == 15.0
        assert dados['desconto'] == 0.0
        assert dados['total_devido'] == '1025.00'
        assert dados['formatado']['total_devido'] == 'R$ 1.025,00'
        assert dados['diferenca'] == '-25.00'
        assert dados['diferenca_texto'] == 'R$ 25,00 abaixo do devido'

    def test_previa_acima_e_igual(self, cliente):
        parcela = _parcela_vencida(dias=30)
        hoje = timezone.localdate().isoformat()

        acima = cliente.get(_url_previa(parcela), {'data': hoje, 'valor': '1035,00'}).json()
        igual = cliente.get(_url_previa(parcela), {'data': hoje, 'valor': '1025.00'}).json()

        assert acima['diferenca_texto'] == 'R$ 10,00 acima do devido'
        assert igual['diferenca_texto'] == 'Igual ao total devido'

    def test_previa_nao_grava_nada(self, cliente):
        parcela = _parcela_vencida(dias=30)
        antes = Parcela.objects.values().get(pk=parcela.pk)

        cliente.get(_url_previa(parcela), {'data': timezone.localdate().isoformat(), 'valor': '1'})

        assert Parcela.objects.values().get(pk=parcela.pk) == antes
        assert not HistoricoPagamento.objects.filter(parcela=parcela).exists()

    def test_valores_da_previa_batem_com_o_gravado(self, cliente):
        parcela = _parcela_vencida(dias=17, valor_desconto=Decimal('3.00'))
        data = (timezone.localdate() - timedelta(days=2)).isoformat()
        previa = cliente.get(_url_previa(parcela), {'data': data}).json()

        resp = cliente.post(_url(parcela), {
            'valor_pago': previa['total_devido'], 'data_pagamento': data,
            'forma_pagamento': 'PIX', 'total_previsto': previa['total_devido'],
        })

        assert resp.status_code == 302
        h = HistoricoPagamento.objects.get(parcela=parcela)
        assert h.valor_juros == Decimal(str(previa['juros'])).quantize(Decimal('0.01'))
        assert h.valor_multa == Decimal(str(previa['multa'])).quantize(Decimal('0.01'))
        assert h.valor_desconto == Decimal('3.00')
        assert h.valor_parcela + h.valor_juros + h.valor_multa - h.valor_desconto == \
            Decimal(previa['total_devido'])
        assert h.valor_pago == Decimal(previa['total_devido'])

    def test_get_do_formulario_traz_composicao_do_servidor(self, cliente):
        parcela = _parcela_vencida(dias=30)

        resp = cliente.get(_url(parcela))

        comp = resp.context['composicao']
        assert comp == parcela.composicao_pagamento(parcela.data_vencimento)
        assert resp.context['form_dados']['total_previsto'] == f"{comp['total_devido']:.2f}"
        assert 'Registrar pagamento de' in resp.content.decode()

    def test_previa_de_outra_imobiliaria_e_negada(self):
        parcela = _parcela_vencida()
        outra = ImobiliariaFactory()
        user = UserFactory()
        AcessoUsuarioFactory(usuario=user, contabilidade=outra.contabilidade, imobiliaria=outra)
        c = Client()
        c.force_login(user)

        resp = c.get(_url_previa(parcela), {'data': timezone.localdate().isoformat()})

        assert resp.status_code in (403, 404)


class TestNovaConfirmacaoQuandoTotalMuda:

    def test_total_diferente_do_visto_nao_grava(self, cliente):
        parcela = _parcela_vencida(dias=30)
        hoje = timezone.localdate().isoformat()

        resp = cliente.post(_url(parcela), {
            'valor_pago': '1000.00', 'data_pagamento': hoje, 'forma_pagamento': 'PIX',
            'total_previsto': '1000.00',  # o operador viu R$ 1.000; o devido hoje é R$ 1.025
            'observacoes': 'recebido no balcão',
        })

        assert resp.status_code == 200
        parcela.refresh_from_db()
        assert parcela.pago is False
        assert not HistoricoPagamento.objects.filter(parcela=parcela).exists()
        assert resp.context['total_mudou'] == {'antes': Decimal('1000.00'), 'depois': Decimal('1025.00')}
        # o que foi preenchido é preservado e o novo total vai para a nova confirmação
        assert resp.context['form_dados']['observacoes'] == 'recebido no balcão'
        assert resp.context['form_dados']['total_previsto'] == '1025.00'
        assert resp.context['diferenca_texto'] == 'R$ 25,00 abaixo do devido'
        assert 'o total devido mudou' in resp.content.decode()

    def test_reconfirmado_com_o_novo_total_grava(self, cliente):
        parcela = _parcela_vencida(dias=30)
        hoje = timezone.localdate().isoformat()
        dados = {'valor_pago': '1000.00', 'data_pagamento': hoje, 'forma_pagamento': 'PIX',
                 'total_previsto': '1000.00'}
        cliente.post(_url(parcela), dados)

        resp = cliente.post(_url(parcela), {**dados, 'total_previsto': '1025.00'})

        assert resp.status_code == 302
        parcela.refresh_from_db()
        assert parcela.pago is True
        # regra atual (pagamento parcial/crédito são da HU-29): grava o valor informado
        assert parcela.valor_pago == Decimal('1000.00')


class TestRecibo:

    def test_apos_gravar_abre_recibo_com_saldo(self, cliente):
        parcela = _parcela_vencida(dias=30)
        hoje = timezone.localdate().isoformat()

        resp = cliente.post(_url(parcela), {
            'valor_pago': '1025.00', 'data_pagamento': hoje, 'forma_pagamento': 'PIX',
            'total_previsto': '1025.00'}, follow=True)

        h = HistoricoPagamento.objects.get(parcela=parcela)
        url_recibo = reverse('financeiro:recibo_pagamento',
                             args=[encode_id(parcela.pk), encode_id(h.pk)])
        assert resp.redirect_chain[-1][0] == url_recibo
        assert resp.context['pagamento'] == h
        assert resp.context['total_devido'] == Decimal('1025.00')
        assert resp.context['saldo_devedor'] == parcela.contrato.calcular_saldo_devedor()
        assert resp.context['parcelas_em_aberto'] == parcela.contrato.parcelas.filter(pago=False).count()
        assert 'Imprimir recibo' in resp.content.decode()

    def test_detalhe_da_parcela_paga_tem_link_do_recibo(self, cliente):
        parcela = _parcela_vencida(dias=30)
        cliente.post(_url(parcela), {
            'valor_pago': '1025.00', 'data_pagamento': timezone.localdate().isoformat(),
            'forma_pagamento': 'PIX', 'total_previsto': '1025.00'})
        h = HistoricoPagamento.objects.get(parcela=parcela)

        resp = cliente.get(reverse('financeiro:detalhe_parcela', args=[encode_id(parcela.pk)]))

        assert reverse('financeiro:recibo_pagamento',
                       args=[encode_id(parcela.pk), encode_id(h.pk)]) in resp.content.decode()

    def test_recibo_de_outra_parcela_da_404(self, cliente):
        p1 = _parcela_vencida()
        p2 = _parcela_vencida()
        h = HistoricoPagamento.objects.create(
            parcela=p2, data_pagamento=timezone.localdate(), valor_pago=Decimal('1'),
            valor_parcela=Decimal('1'))

        resp = cliente.get(reverse('financeiro:recibo_pagamento',
                                   args=[encode_id(p1.pk), encode_id(h.pk)]))

        assert resp.status_code == 404

    def test_recibo_de_outra_imobiliaria_e_negado(self):
        parcela = _parcela_vencida()
        h = HistoricoPagamento.objects.create(
            parcela=parcela, data_pagamento=timezone.localdate(), valor_pago=Decimal('1'),
            valor_parcela=Decimal('1'))
        outra = ImobiliariaFactory()
        user = UserFactory()
        AcessoUsuarioFactory(usuario=user, contabilidade=outra.contabilidade, imobiliaria=outra)
        c = Client()
        c.force_login(user)

        resp = c.get(reverse('financeiro:recibo_pagamento',
                             args=[encode_id(parcela.pk), encode_id(h.pk)]))

        assert resp.status_code in (403, 404)


class TestDataPadraoNaoFutura:
    """Bug 15 (só a parte da data padrão)."""

    def test_parcela_a_vencer_tem_hoje_como_data_padrao(self, cliente):
        hoje = timezone.localdate()
        parcela = ParcelaFactory(contrato=_contrato(), valor_atual=Decimal('500.00'),
                                 data_vencimento=hoje + timedelta(days=20))

        resp = cliente.get(_url(parcela))

        assert resp.context['form_dados']['data_pagamento'] == hoje.isoformat()
        assert f'max="{hoje.isoformat()}"' in resp.content.decode()

    def test_envio_padrao_do_formulario_registra_pagamento_antecipado(self, cliente):
        hoje = timezone.localdate()
        parcela = ParcelaFactory(contrato=_contrato(), valor_atual=Decimal('500.00'),
                                 data_vencimento=hoje + timedelta(days=20))
        padrao = cliente.get(_url(parcela)).context['form_dados']

        resp = cliente.post(_url(parcela), {
            'data_pagamento': padrao['data_pagamento'], 'valor_pago': padrao['valor_pago'],
            'forma_pagamento': padrao['forma_pagamento'], 'total_previsto': padrao['total_previsto'],
        })

        assert resp.status_code == 302
        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.data_pagamento == hoje

    def test_parcela_vencida_mantem_o_vencimento_como_padrao(self, cliente):
        parcela = _parcela_vencida(dias=10)

        resp = cliente.get(_url(parcela))

        assert resp.context['form_dados']['data_pagamento'] == parcela.data_vencimento.isoformat()
