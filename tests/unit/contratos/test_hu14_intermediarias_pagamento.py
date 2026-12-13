"""
HU-14 / HU-11 / HU-01 — correções nas prestações intermediárias.

- HU-14 RN-03/CT-05: pagar intermediária cria HistoricoPagamento (MANUAL, forma
  informada), deixa a parcela vinculada paga com status_boleto coerente e
  sincroniza a quitação, tudo numa transação.
- HU-11: total pago da rescisão não conta duas vezes a intermediária paga que
  tem parcela vinculada paga.
- HU-01 RN-03 / HU-14 RN-02: soma das intermediárias ≤ 80% do financiado no
  assistente e em criar_intermediaria.
- HU-14: falha do boleto ou ValidationError não deixam parcela órfã nem 500.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse

from contratos.models import PrestacaoIntermediaria, StatusContrato
from core.hashids_utils import encode_id
from financeiro.models import HistoricoPagamento, Parcela, StatusBoleto, TipoParcela
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory, SuperUserFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


def _contrato(imobiliaria=None, **kw):
    imobiliaria = imobiliaria or ImobiliariaFactory()
    # valor_total 100.000, entrada 10.000 → financiado 90.000; limite 80% = 72.000
    return ContratoFactory(imovel=ImovelFactory(imobiliaria=imobiliaria), **kw)


def _intermediaria(contrato, seq=1, mes=6, valor='5000.00'):
    return PrestacaoIntermediaria.objects.create(
        contrato=contrato, numero_sequencial=seq, mes_vencimento=mes, valor=Decimal(valor))


def _parcela_vinculada(inter, **kw):
    parcela = Parcela.objects.create(
        contrato=inter.contrato,
        numero_parcela=inter.contrato.numero_parcelas + inter.numero_sequencial,
        data_vencimento=inter.data_vencimento,
        valor_original=inter.valor, valor_atual=inter.valor,
        tipo_parcela=TipoParcela.INTERMEDIARIA, **kw)
    PrestacaoIntermediaria.objects.filter(pk=inter.pk).update(parcela_vinculada=parcela)
    inter.refresh_from_db()
    return parcela


def _pagar(cliente, inter, **dados):
    payload = {'valor_pago': str(inter.valor), 'data_pagamento': date.today().isoformat(),
               'forma_pagamento': 'PIX'}
    payload.update(dados)
    return cliente.post(reverse('contratos:intermediarias_pagar', args=[encode_id(inter.pk)]),
                        payload)


# ─── Item 2: pagamento da intermediária ──────────────────────────────────────

class TestPagarIntermediaria:

    def test_cria_historico_manual_com_forma_informada(self, cliente):
        inter = _intermediaria(_contrato())
        resp = _pagar(cliente, inter)

        assert resp.status_code == 200, resp.content
        inter.refresh_from_db()
        assert inter.paga is True
        assert inter.parcela_vinculada is not None
        assert inter.parcela_vinculada.tipo_parcela == TipoParcela.INTERMEDIARIA
        assert inter.parcela_vinculada.pago is True
        hist = HistoricoPagamento.objects.get(parcela=inter.parcela_vinculada)
        assert hist.origem_pagamento == 'MANUAL'
        assert hist.forma_pagamento == 'PIX'
        assert hist.valor_pago == Decimal('5000.00')

    def test_parcela_vinculada_com_boleto_fica_paga_com_status_pago(self, cliente):
        inter = _intermediaria(_contrato())
        parcela = _parcela_vinculada(inter, status_boleto=StatusBoleto.GERADO, nosso_numero='777')

        resp = _pagar(cliente, inter, forma_pagamento='BOLETO')

        assert resp.status_code == 200, resp.content
        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.status_boleto == StatusBoleto.PAGO
        assert parcela.data_pagamento == date.today()
        assert HistoricoPagamento.objects.filter(parcela=parcela, forma_pagamento='BOLETO').count() == 1

    def test_ultima_pendencia_quita_contrato(self, cliente):
        contrato = _contrato()
        inter = _intermediaria(contrato)
        _parcela_vinculada(inter)
        contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).update(
            pago=True, valor_pago=Decimal('1.00'), data_pagamento=date.today())

        assert _pagar(cliente, inter).status_code == 200
        contrato.refresh_from_db()
        assert contrato.status == StatusContrato.QUITADO

    def test_forma_invalida_retorna_400_sem_gravar(self, cliente):
        inter = _intermediaria(_contrato())
        resp = _pagar(cliente, inter, forma_pagamento='BITCOIN')

        assert resp.status_code == 400
        inter.refresh_from_db()
        assert inter.paga is False
        assert not HistoricoPagamento.objects.exists()

    def test_falha_no_historico_desfaz_tudo(self, cliente):
        inter = _intermediaria(_contrato())
        parcela = _parcela_vinculada(inter)
        with patch.object(HistoricoPagamento.objects, 'create', side_effect=RuntimeError('falha')):
            resp = _pagar(cliente, inter)

        assert resp.status_code == 500
        inter.refresh_from_db()
        parcela.refresh_from_db()
        assert inter.paga is False
        assert parcela.pago is False

    def test_validation_error_retorna_400(self, cliente):
        inter = _intermediaria(_contrato())
        # dado legado inválido: mês além do prazo → full_clean no save falha
        PrestacaoIntermediaria.objects.filter(pk=inter.pk).update(mes_vencimento=999)
        resp = _pagar(cliente, inter)

        assert resp.status_code == 400
        assert resp.json()['sucesso'] is False
        assert not Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).exists()

    def test_outra_imobiliaria_e_recusada(self):
        inter = _intermediaria(_contrato())
        outra = ImobiliariaFactory()
        user = UserFactory()
        AcessoUsuarioFactory(usuario=user, contabilidade=outra.contabilidade, imobiliaria=outra)
        c = Client()
        c.force_login(user)

        # IsolamentoAcessoMiddleware/verificar_acesso_tenant: 403, sem ação
        assert _pagar(c, inter).status_code in (403, 404)
        inter.refresh_from_db()
        assert inter.paga is False


# ─── Item 3: rescisão sem contagem dupla ─────────────────────────────────────

class TestRescisaoSemContagemDupla:

    def test_intermediaria_paga_com_parcela_vinculada_conta_uma_vez(self):
        contrato = _contrato()
        inter = _intermediaria(contrato)
        _parcela_vinculada(inter, pago=True, valor_pago=Decimal('5000.00'),
                           data_pagamento=date.today())
        PrestacaoIntermediaria.objects.filter(pk=inter.pk).update(
            paga=True, valor_pago=Decimal('5000.00'), data_pagamento=date.today())

        r = contrato.calcular_rescisao()

        assert r['valor_pago_total'] == contrato.valor_entrada + Decimal('5000.00')
        assert r['valor_pago_intermediarias'] == Decimal('5000.00')
        assert r['valor_pago_parcelas'] == Decimal('0.00')

    def test_intermediaria_paga_sem_parcela_e_parcela_vinculada_paga_sem_flag(self):
        contrato = _contrato()
        sem_parcela = _intermediaria(contrato, seq=1)
        PrestacaoIntermediaria.objects.filter(pk=sem_parcela.pk).update(
            paga=True, valor_pago=Decimal('5000.00'))
        so_parcela = _intermediaria(contrato, seq=2, mes=7, valor='3000.00')
        _parcela_vinculada(so_parcela, pago=True, valor_pago=Decimal('3000.00'),
                           data_pagamento=date.today())

        r = contrato.calcular_rescisao()

        assert r['valor_pago_total'] == contrato.valor_entrada + Decimal('8000.00')


# ─── Item 4: limite de 80% das intermediárias ────────────────────────────────

class TestLimiteIntermediarias:

    def _criar(self, cliente, contrato, valor):
        return cliente.post(
            reverse('contratos:intermediarias_criar', args=[encode_id(contrato.pk)]),
            {'mes_vencimento': 6, 'valor': valor}, content_type='application/json')

    def test_criar_dentro_do_limite(self, cliente):
        contrato = _contrato()
        _intermediaria(contrato, valor='40000.00')
        resp = self._criar(cliente, contrato, '32000.00')  # 72.000 = 80%

        assert resp.status_code == 200, resp.content
        assert contrato.intermediarias.count() == 2

    def test_criar_acima_do_limite_rejeita(self, cliente):
        contrato = _contrato()
        _intermediaria(contrato, valor='70000.00')
        resp = self._criar(cliente, contrato, '15000.00')  # 85.000 > 72.000

        assert resp.status_code == 400
        assert '80%' in resp.json()['erro']
        assert contrato.intermediarias.count() == 1

    def test_criar_outra_imobiliaria_e_recusada(self):
        contrato = _contrato()
        outra = ImobiliariaFactory()
        user = UserFactory()
        AcessoUsuarioFactory(usuario=user, contabilidade=outra.contabilidade, imobiliaria=outra)
        c = Client()
        c.force_login(user)

        assert self._criar(c, contrato, '1000.00').status_code in (403, 404)
        assert contrato.intermediarias.count() == 0

    def _wizard_session(self, cliente):
        s = cliente.session
        s['wizard_contrato'] = {'basico': {'valor_total': '100000.00', 'valor_entrada': '10000.00',
                                           'numero_parcelas': 60}}
        s.save()

    def test_assistente_manual_acima_do_limite_rejeita(self, cliente):
        self._wizard_session(cliente)
        resp = cliente.post(reverse('contratos:wizard', kwargs={'step': 'intermediarias'}), {
            'modo': 'manual', 'inter_count': 2,
            'inter_0_seq': 1, 'inter_0_mes': 6, 'inter_0_valor': '50000.00',
            'inter_1_seq': 2, 'inter_1_mes': 12, 'inter_1_valor': '30000.00',
        })

        assert resp.status_code == 302
        assert resp.url.endswith('/intermediarias/')
        assert 'intermediarias_lista' not in cliente.session['wizard_contrato']
        msgs = [str(m) for m in resp.wsgi_request._messages]
        assert any('80%' in m for m in msgs)

    def test_assistente_padrao_acima_do_limite_rejeita(self, cliente):
        self._wizard_session(cliente)
        resp = cliente.post(reverse('contratos:wizard', kwargs={'step': 'intermediarias'}), {
            'modo': 'padrao', 'valor': '20000.00', 'intervalo_meses': 6,
            'numero_ocorrencias': 4, 'mes_inicio': 6,  # 80.000 > 72.000
        })

        assert 'intermediarias_lista' not in cliente.session['wizard_contrato']
        assert resp.status_code in (200, 302)
        assert '80%' in resp.content.decode() or any(
            '80%' in str(m) for m in resp.wsgi_request._messages)

    def test_assistente_dentro_do_limite_avanca(self, cliente):
        self._wizard_session(cliente)
        resp = cliente.post(reverse('contratos:wizard', kwargs={'step': 'intermediarias'}), {
            'modo': 'manual', 'inter_count': 1,
            'inter_0_seq': 1, 'inter_0_mes': 6, 'inter_0_valor': '72000.00',
        })

        assert resp.status_code == 302
        assert resp.url.endswith('/preview/')


# ─── Item 5: boleto da intermediária sem parcela órfã ────────────────────────

class TestGerarBoletoIntermediaria:

    def _url(self, inter):
        return reverse('contratos:intermediarias_gerar_boleto', args=[encode_id(inter.pk)])

    def _setup(self):
        contrato = _contrato()
        ContaBancariaFactory(imobiliaria=contrato.imobiliaria, principal=True, ativo=True)
        return _intermediaria(contrato)

    def test_falha_do_boleto_nao_deixa_parcela_e_permite_nova_tentativa(self, cliente):
        inter = self._setup()
        with patch.object(Parcela, 'gerar_boleto', return_value={'sucesso': False, 'erro': 'banco fora'}):
            resp = cliente.post(self._url(inter), {})
        assert resp.status_code == 400
        inter.refresh_from_db()
        assert inter.parcela_vinculada is None
        assert not Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).exists()

        with patch.object(Parcela, 'gerar_boleto', return_value={'sucesso': True, 'nosso_numero': '1'}):
            resp = cliente.post(self._url(inter), {})
        assert resp.status_code == 200, resp.content
        inter.refresh_from_db()
        assert inter.parcela_vinculada is not None

    def test_excecao_do_boleto_nao_deixa_parcela(self, cliente):
        inter = self._setup()
        with patch.object(Parcela, 'gerar_boleto', side_effect=RuntimeError('timeout')):
            resp = cliente.post(self._url(inter), {})
        assert resp.status_code == 500
        assert not Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).exists()

    def test_validation_error_retorna_400_sem_parcela_orfa(self, cliente):
        inter = self._setup()
        PrestacaoIntermediaria.objects.filter(pk=inter.pk).update(mes_vencimento=999)
        with patch.object(Parcela, 'gerar_boleto', return_value={'sucesso': True}):
            resp = cliente.post(self._url(inter), {})
        assert resp.status_code == 400
        assert resp.json()['sucesso'] is False
        assert not Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).exists()

    def test_parcela_vinculada_sem_boleto_e_reaproveitada(self, cliente):
        inter = self._setup()
        parcela = _parcela_vinculada(inter)  # ex.: criada sem conta bancária
        with patch.object(Parcela, 'gerar_boleto', return_value={'sucesso': True, 'nosso_numero': '1'}):
            resp = cliente.post(self._url(inter), {})
        assert resp.status_code == 200, resp.content
        assert resp.json()['parcela_id'] == parcela.pk
        assert Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).count() == 1

    def test_conta_de_outra_imobiliaria_404(self, cliente):
        inter = self._setup()
        conta_alheia = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), ativo=True)
        with patch.object(Parcela, 'gerar_boleto', return_value={'sucesso': True}) as m:
            resp = cliente.post(self._url(inter), {'conta_bancaria_id': conta_alheia.pk})
        assert resp.status_code == 404
        m.assert_not_called()
        assert not Parcela.objects.filter(tipo_parcela=TipoParcela.INTERMEDIARIA).exists()
