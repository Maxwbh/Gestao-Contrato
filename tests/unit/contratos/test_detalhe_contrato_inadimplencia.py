"""
Detalhe do contrato — entrega 1 da revisão de UX.

- contadores dos filtros de parcelas (todas, em aberto, vencidas, a vencer, pagas);
- inadimplência no valor de hoje pelo cálculo compartilhado (D32);
- rótulos dos indicadores com a composição e a memória de cálculo;
- cada linha da tabela marcada com a sua situação, para o filtro.
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from financeiro.services.valor_atualizado import valor_atualizado_parcela
from tests.fixtures.factories import ContratoFactory, SuperUserFactory


@pytest.fixture
def client_logado(client, db):
    client.force_login(SuperUserFactory())
    return client


@pytest.fixture
def contrato_com_atraso(db):
    """Contrato com 2 parcelas pagas, 3 vencidas em aberto e o resto a vencer."""
    contrato = ContratoFactory()
    hoje = timezone.localdate()
    parcelas = list(contrato.parcelas.order_by('numero_parcela'))
    assert len(parcelas) >= 6, 'a fábrica precisa gerar ao menos 6 parcelas'
    for i, p in enumerate(parcelas):
        if i < 2:
            p.data_vencimento = hoje - timedelta(days=150 - i * 30)
            p.pago = True
            p.valor_pago = p.valor_atual
            p.data_pagamento = p.data_vencimento
        elif i < 5:
            p.data_vencimento = hoje - timedelta(days=90 - (i - 2) * 30)
        else:
            p.data_vencimento = hoje + timedelta(days=30 * (i - 4))
        p.save()
    return contrato


def _detalhe(client, contrato):
    resp = client.get(reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)}))
    assert resp.status_code == 200
    return resp


@pytest.mark.django_db
class TestContadoresEInadimplencia:

    def test_contadores_dos_filtros(self, client_logado, contrato_com_atraso):
        ctx = _detalhe(client_logado, contrato_com_atraso).context
        total = contrato_com_atraso.parcelas.count()
        assert ctx['contagem_parcelas'] == {
            'todas': total,
            'abertas': total - 2,
            'vencidas': 3,
            'a_vencer': total - 5,
            'pagas': 2,
        }
        assert ctx['parcelas_atrasadas'] == 3

    def test_inadimplencia_usa_o_calculo_compartilhado(self, client_logado, contrato_com_atraso):
        ctx = _detalhe(client_logado, contrato_com_atraso).context
        hoje = timezone.localdate()
        vencidas = contrato_com_atraso.parcelas.filter(pago=False, data_vencimento__lt=hoje)
        esperado = sum((valor_atualizado_parcela(p, hoje).total for p in vencidas), Decimal('0'))
        ina = ctx['inadimplencia']
        assert ina.quantidade == 3
        assert ina.total == esperado
        assert ina.total == ina.principal + ina.encargos
        assert ina.encargos > 0

    def test_valor_recebido_separa_entrada_e_parcelas(self, client_logado, contrato_com_atraso):
        ctx = _detalhe(client_logado, contrato_com_atraso).context
        pagas = contrato_com_atraso.parcelas.filter(pago=True)
        soma = sum((p.valor_pago for p in pagas), Decimal('0'))
        assert ctx['valor_pago_parcelas'] == soma
        assert ctx['valor_pago'] == soma + contrato_com_atraso.valor_entrada


@pytest.mark.django_db
class TestTelaEntrega1:

    def test_alerta_de_inadimplencia_com_acoes(self, client_logado, contrato_com_atraso):
        html = _detalhe(client_logado, contrato_com_atraso).content.decode()
        assert 'class="ct-inadimplencia' in html
        assert '3 parcelas em atraso' in html
        assert 'Atualizado hoje' in html
        assert 'data-filtro-parcelas="vencidas"' in html
        assert reverse('financeiro:renegociar_parcelas', args=[contrato_com_atraso.pk]) in html

    def test_sem_alerta_sem_atraso(self, client_logado, db):
        contrato = ContratoFactory()
        hoje = timezone.localdate()
        for i, p in enumerate(contrato.parcelas.order_by('numero_parcela')):
            p.data_vencimento = hoje + timedelta(days=30 * (i + 1))
            p.save()
        html = _detalhe(client_logado, contrato).content.decode()
        assert 'class="ct-inadimplencia' not in html

    def test_sem_alerta_em_contrato_cancelado(self, client_logado, contrato_com_atraso):
        contrato_com_atraso.status = 'CANCELADO'
        contrato_com_atraso.save(update_fields=['status'])
        html = _detalhe(client_logado, contrato_com_atraso).content.decode()
        assert 'class="ct-inadimplencia' not in html

    def test_indicadores_dizem_o_que_somam(self, client_logado, contrato_com_atraso):
        html = _detalhe(client_logado, contrato_com_atraso).content.decode()
        for rotulo in ('Valor do contrato', 'original, sem reajustes', 'Valor recebido',
                       'entrada + parcelas pagas', 'Saldo devedor', 'Progresso',
                       'Como estes valores são calculados'):
            assert rotulo in html

    def test_filtros_e_situacao_das_linhas(self, client_logado, contrato_com_atraso):
        html = _detalhe(client_logado, contrato_com_atraso).content.decode()
        for filtro in ('todas', 'abertas', 'vencidas', 'a_vencer', 'pagas'):
            assert f'data-filtro="{filtro}"' in html
        assert html.count('data-situacao="pagas"') == 2
        assert html.count('data-situacao="vencidas"') == 3
        assert 'Atualizado hoje' in html
        assert '>Ações<' in html
        assert 'max-height: 600px' not in html
