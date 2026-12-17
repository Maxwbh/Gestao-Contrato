"""
Revisão final (hml → main) — regressões do app financeiro.

1. WhatsApp/SMS do boleto: parcela vencida vai com o total atualizado (D32).
2. Competência: boleto cancelado com parcela em aberto continua (D32).
3. Painel: séries de vencidas/em aberto pela seleção compartilhada (D32) e
   "Top 10 compradores com mais atraso" pelo total atualizado.
4. Baixa via AJAX e antecipação invalidam o link público (D33); a baixa via
   AJAX liquida a cobrança registrada (Boleto-API), como o formulário.
5. Estorno zera o desconto da baixa desfeita (não reduz a próxima cobrança).
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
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
    c = ContratoFactory(percentual_multa=Decimal('2.00'),
                        percentual_juros_mora=Decimal('1.00'))
    c.parcelas.all().delete()
    return c


def _parcela(contrato, vencimento, valor='1000.00', **extra):
    dados = dict(contrato=contrato, data_vencimento=vencimento,
                 valor_original=Decimal(valor), valor_atual=Decimal(valor))
    dados.update(extra)
    return ParcelaFactory(**dados)


def _com_boleto(contrato, vencimento, **extra):
    from financeiro.models import StatusBoleto
    return _parcela(contrato, vencimento, status_boleto=StatusBoleto.REGISTRADO,
                    nosso_numero='12345678', linha_digitavel='1' * 47, **extra)


# ---------------------------------------------------------------------------
# 1. WhatsApp / SMS
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestValorNoEnvioDoBoleto:

    def _enviar(self, cliente, parcela, canal):
        servico = 'ServicoWhatsApp' if canal == 'whatsapp' else 'ServicoSMS'
        with patch(f'notificacoes.services.{servico}.enviar',
                   return_value=(True, 'ext')) as enviar:
            r = cliente.post(reverse(f'financeiro:boleto_{canal}', args=[encode_id(parcela.pk)]),
                             {'telefone': '+5531999999999'})
        assert r.status_code == 200, r.content
        return enviar.call_args[0][1]

    def test_whatsapp_vencida_envia_total_atualizado(self, cliente, contrato):
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        hoje = timezone.localdate()
        p = _com_boleto(contrato, hoje - timedelta(days=30))
        total = valor_atualizado_parcela(p, hoje).total
        assert total > Decimal('1000.00')
        esperado = f'{total:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
        msg = self._enviar(cliente, p, 'whatsapp')
        assert f'Valor: R$ {esperado}' in msg

    def test_sms_vencida_envia_total_atualizado(self, cliente, contrato):
        from financeiro.services.valor_atualizado import valor_atualizado_parcela
        hoje = timezone.localdate()
        p = _com_boleto(contrato, hoje - timedelta(days=30))
        total = valor_atualizado_parcela(p, hoje).total
        msg = self._enviar(cliente, p, 'sms')
        assert f'(R${total:.2f})' in msg

    def test_a_vencer_envia_valor_nominal(self, cliente, contrato):
        p = _com_boleto(contrato, timezone.localdate() + timedelta(days=5))
        assert 'Valor: R$ 1.000,00' in self._enviar(cliente, p, 'whatsapp')
        assert '(R$1000.00)' in self._enviar(cliente, p, 'sms')


# ---------------------------------------------------------------------------
# 2. Competência
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_competencia_mantem_parcela_aberta_com_boleto_cancelado(contrato):
    from contratos.models import StatusContrato
    from core.models import Imobiliaria
    from financeiro.models import StatusBoleto
    from financeiro.views import _titulos_competencia

    hoje = timezone.localdate()
    venc = hoje.replace(day=1)
    aberta = _parcela(contrato, venc, status_boleto=StatusBoleto.CANCELADO)
    cancelado = ContratoFactory(imovel__imobiliaria=contrato.imobiliaria,
                                status=StatusContrato.CANCELADO)
    cancelado.parcelas.all().delete()
    fora = _parcela(cancelado, venc)

    imobs = Imobiliaria.objects.filter(pk=contrato.imobiliaria_id)
    titulos, _, _ = _titulos_competencia(imobs, contrato.imobiliaria_id,
                                         venc.month, venc.year, hoje)
    ids = set(titulos.values_list('pk', flat=True))
    assert aberta.pk in ids
    assert fora.pk not in ids


# ---------------------------------------------------------------------------
# 3. Painel
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_api_dashboard_nao_conta_vencida_de_contrato_cancelado(cliente, contrato):
    from contratos.models import StatusContrato
    cache.clear()
    hoje = timezone.localdate()
    _parcela(contrato, hoje - timedelta(days=10))
    cancelado = ContratoFactory(imovel__imobiliaria=contrato.imobiliaria,
                                status=StatusContrato.CANCELADO)
    cancelado.parcelas.all().delete()
    _parcela(cancelado, hoje - timedelta(days=10))
    _parcela(cancelado, hoje + timedelta(days=10))

    r = cliente.get(reverse('financeiro:api_dashboard_dados'),
                    {'imobiliaria': contrato.imobiliaria_id})
    assert r.status_code == 200
    dados = r.json()
    assert dados['status_parcelas']['data'][1:] == [0, 1]  # pendentes, vencidas
    assert sum(dados['inadimplencia_faixas']['data']) == 1
    assert sum(dados['inadimplencia_mensal']['quantidades']) == 1
    cache.clear()


@pytest.mark.django_db
def test_dashboard_imobiliaria_top_atraso_pelo_total_atualizado(cliente, contrato):
    from financeiro.services.valor_atualizado import valor_atualizado_parcela
    hoje = timezone.localdate()
    p = _parcela(contrato, hoje - timedelta(days=40))
    r = cliente.get(reverse('financeiro:dashboard_imobiliaria',
                            args=[contrato.imobiliaria_id]))
    assert r.status_code == 200
    itens = r.context['compradores_atraso']
    assert len(itens) == 1
    item = itens[0]
    assert item['contrato'].pk == contrato.pk
    assert item['comprador'].pk == contrato.comprador_id
    assert item['qtd_parcelas'] == 1
    assert item['dias_atraso'] == 40
    assert item['valor_atraso'] == valor_atualizado_parcela(p, hoje).total
    assert item['valor_atraso'] > Decimal('1000.00')


# ---------------------------------------------------------------------------
# 4. Link público e cobrança na baixa via AJAX e na antecipação
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_pagar_parcela_ajax_invalida_link_e_liquida_cobranca(cliente, contrato):
    from financeiro.models import EventoCobrancaApi, Parcela, StatusCobranca
    p = _com_boleto(contrato, timezone.localdate() + timedelta(days=5),
                    status_cobranca=StatusCobranca.REGISTRADA, cobranca_id='cob-1')
    token = p.token_publico
    r = cliente.post(reverse('financeiro:pagar_parcela_ajax', args=[encode_id(p.pk)]),
                     {'valor_pago': '1000.00'})
    assert r.status_code == 200, r.content
    p = Parcela.objects.get(pk=p.pk)
    assert p.pago is True
    assert p.token_publico != token
    assert p.status_cobranca == StatusCobranca.LIQUIDADA
    assert EventoCobrancaApi.objects.filter(parcela=p, event='conciliacao.manual').exists()


@pytest.mark.django_db
def test_antecipacao_invalida_link(cliente, contrato):
    from financeiro.models import Parcela
    hoje = timezone.localdate()
    p = _parcela(contrato, hoje + timedelta(days=60), numero_parcela=1)
    token = p.token_publico
    url = reverse('financeiro:simulador_antecipacao', args=[contrato.pk])
    previa = cliente.post(url, {'action': 'preview', 'parcelas': [p.pk],
                                'desconto': '10'}).context['preview']
    r = cliente.post(url, {
        'action': 'aplicar', 'parcelas': [p.pk], 'desconto': str(previa['desconto_perc']),
        'total_previsto': str(previa['total_antecipado']), 'qtd_prevista': previa['qtd'],
        'data_simulacao': previa['data_simulacao'].isoformat(),
    })
    assert r.status_code == 302
    p = Parcela.objects.get(pk=p.pk)
    assert p.pago is True
    assert p.token_publico != token


@pytest.mark.django_db
def test_antecipacao_liquida_cobranca_registrada(cliente, contrato):
    from financeiro.models import EventoCobrancaApi, Parcela, StatusCobranca
    hoje = timezone.localdate()
    p = _com_boleto(contrato, hoje + timedelta(days=60), numero_parcela=1,
                    status_cobranca=StatusCobranca.REGISTRADA, cobranca_id='cob-2')
    url = reverse('financeiro:simulador_antecipacao', args=[contrato.pk])
    previa = cliente.post(url, {'action': 'preview', 'parcelas': [p.pk],
                                'desconto': '10'}).context['preview']
    cliente.post(url, {
        'action': 'aplicar', 'parcelas': [p.pk], 'desconto': str(previa['desconto_perc']),
        'total_previsto': str(previa['total_antecipado']), 'qtd_prevista': previa['qtd'],
        'data_simulacao': previa['data_simulacao'].isoformat(),
    })
    p = Parcela.objects.get(pk=p.pk)
    assert p.pago is True
    assert p.status_cobranca == StatusCobranca.LIQUIDADA
    assert EventoCobrancaApi.objects.filter(parcela=p, event='conciliacao.manual').exists()


# ---------------------------------------------------------------------------
# 5. Desconto residual de pagamento estornado
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_cancelar_pagamento_zera_desconto(contrato):
    p = _parcela(contrato, timezone.localdate() + timedelta(days=5),
                 pago=True, data_pagamento=timezone.localdate(),
                 valor_pago=Decimal('900.00'), valor_desconto=Decimal('100.00'))
    p.cancelar_pagamento()
    p.refresh_from_db()
    assert p.pago is False
    assert p.valor_desconto == Decimal('0.00')
    # O estorno não deixa resíduo que reduza a próxima cobrança.
    comp = p.composicao_pagamento(timezone.localdate())
    assert comp['desconto'] == Decimal('0.00')
    assert comp['total_devido'] == Decimal('1000.00')
