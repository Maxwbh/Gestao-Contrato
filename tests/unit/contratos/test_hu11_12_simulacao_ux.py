"""
HU-11 (rescisão) e HU-12 (cessão) — revisão de UX, entrega 3.

Não existe efetivação de rescisão nem de cessão no sistema (decisão funcional
pendente): as duas telas são simulações. Aqui se garante que

- a tela e a impressão dizem que é simulação e que nada foi alterado;
- os valores mostrados vêm do mesmo cálculo do modelo (`calcular_rescisao` /
  `calcular_cessao`), com data de referência e posição dos pagamentos;
- simular não grava nada (status, comprador, parcelas);
- registrar um pagamento depois de simular muda a nova simulação (não há
  prévia guardada que possa ser reaproveitada);
- a cessão mostra o quadro informativo "O que falta para transferir";
- contrato de outra imobiliária é negado.
"""
import re
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from contratos.models import StatusContrato
from core.hashids_utils import encode_id
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    ImovelFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(
        imovel=ImovelFactory(imobiliaria=imob_a),
        data_contrato=date(2025, 1, 10),
    )
    contrato_b = ContratoFactory()
    return {'user': user, 'contrato_a': contrato_a, 'contrato_b': contrato_b}


@pytest.fixture
def cli(client, cenario):
    client.force_login(cenario['user'])
    return client


def _url(nome, contrato):
    return reverse(f'contratos:{nome}', kwargs={'hid': encode_id(contrato.pk)})


def _foto_contrato(contrato):
    contrato.refresh_from_db()
    parcelas = tuple(contrato.parcelas.order_by('pk').values_list(
        'pk', 'pago', 'valor_pago', 'valor_atual', 'tipo_parcela',
    ))
    return (contrato.status, contrato.comprador_id, contrato.imobiliaria_id, parcelas)


def _pagar(contrato, n):
    for p in contrato.parcelas.filter(pago=False).order_by('numero_parcela')[:n]:
        p.registrar_pagamento(p.valor_atual, data_pagamento=date(2025, 3, 1))


def _aviso_fora_de_no_print(html):
    """O aviso de simulação não pode estar marcado para sumir na impressão."""
    m = re.search(r'<div class="([^"]*sim-aviso[^"]*)"', html)
    return m is not None and 'no-print' not in m.group(1)


# =============================================================================
# HU-11 — Rescisão
# =============================================================================

@pytest.mark.django_db
class TestSimulacaoRescisao:

    def test_resultado_rotulado_como_simulacao_e_imprimivel(self, cli, cenario):
        c = cenario['contrato_a']
        resp = cli.post(_url('calcular_rescisao', c), {'data_rescisao': '2026-01-10'})
        assert resp.status_code == 200
        html = resp.content.decode()
        assert 'Simulação de rescisão — contrato permanece ativo' in html
        assert 'SIMULAÇÃO — nada foi alterado no contrato.' in html
        assert 'Imprimir simulação' in html
        assert 'Simular rescisão' in html
        # na impressão o aviso continua visível; o formulário e os botões somem
        assert _aviso_fora_de_no_print(html)
        assert '@media print' in html
        assert 'sim-print-only' in html

    def test_get_sem_resultado_ja_avisa_que_e_simulacao(self, cli, cenario):
        resp = cli.get(_url('calcular_rescisao', cenario['contrato_a']))
        assert resp.status_code == 200
        assert 'nada foi alterado no contrato' in resp.content.decode()
        assert resp.context['calculado_em'] is None

    def test_valores_vem_do_calculo_do_modelo(self, cli, cenario):
        c = cenario['contrato_a']
        _pagar(c, 2)
        resp = cli.post(_url('calcular_rescisao', c), {'data_rescisao': '2026-01-10'})
        esperado = c.calcular_rescisao(date(2026, 1, 10))
        assert resp.context['resultado'] == esperado
        assert resp.context['situacao_parcelas']['pagas'] == 2
        assert resp.context['situacao_parcelas']['abertas_normais'] == c.numero_parcelas - 2
        assert resp.context['calculado_em'] is not None
        html = resp.content.decode()
        assert 'Data de referência:</strong> 10/01/2026' in html
        assert 'Pagamentos considerados até:' in html
        # retenções detalhadas e devolução
        for chave in ('saldo_devedor', 'fruicao', 'multa_penal', 'desp_adm',
                      'total_retencoes', 'valor_pago_total', 'devolucao'):
            assert esperado[chave] is not None
        assert 'Saldo devedor (base das retenções)' in html
        assert 'Total de retenções' in html
        assert 'Valor a devolver ao comprador (simulado)' in html

    def test_simular_nao_grava_nada(self, cli, cenario):
        c = cenario['contrato_a']
        _pagar(c, 1)
        antes = _foto_contrato(c)
        cli.post(_url('calcular_rescisao', c), {'data_rescisao': '2026-01-10'})
        assert _foto_contrato(c) == antes
        assert c.status == StatusContrato.ATIVO

    def test_pagamento_depois_da_simulacao_exige_nova_simulacao(self, cli, cenario):
        """Cenário da revisão: simular, registrar pagamento, voltar à simulação.

        Não existe efetivação nem prévia guardada; cada simulação parte do
        estado atual. A simulação feita após o pagamento já reflete o
        pagamento, e a tela avisa que pagamento posterior exige simular de novo.
        """
        c = cenario['contrato_a']
        url = _url('calcular_rescisao', c)
        r1 = cli.post(url, {'data_rescisao': '2026-01-10'}).context['resultado']
        _pagar(c, 1)
        r2 = cli.post(url, {'data_rescisao': '2026-01-10'})
        res2 = r2.context['resultado']
        assert res2['valor_pago_total'] > r1['valor_pago_total']
        assert res2['saldo_devedor'] < r1['saldo_devedor']
        assert res2 == c.calcular_rescisao(date(2026, 1, 10))
        assert 'simule novamente antes de usar estes valores' in r2.content.decode()
        assert c.status == StatusContrato.ATIVO

    def test_contrato_nao_ativo_avisa(self, cli, cenario):
        c = cenario['contrato_a']
        c.status = StatusContrato.QUITADO
        c.save(update_fields=['status'])
        resp = cli.post(_url('calcular_rescisao', c), {'data_rescisao': '2026-01-10'})
        html = resp.content.decode()
        assert 'permanece ativo' not in html
        assert 'Esta simulação pressupõe contrato ativo' in html


# =============================================================================
# HU-12 — Cessão
# =============================================================================

@pytest.mark.django_db
class TestSimulacaoCessao:

    def test_resultado_rotulado_e_quadro_o_que_falta(self, cli, cenario):
        c = cenario['contrato_a']
        _pagar(c, 1)
        resp = cli.post(_url('calcular_cessao', c), {'data_cessao': '2026-01-10'})
        assert resp.status_code == 200
        html = resp.content.decode()
        assert 'Simulação da taxa de cessão — a titularidade não muda' in html
        assert 'SIMULAÇÃO — nada foi alterado no contrato.' in html
        assert _aviso_fora_de_no_print(html)
        assert 'Imprimir simulação' in html
        assert 'O que falta para transferir o contrato' in html
        assert 'Titular atual' in html and c.comprador.nome in html
        assert 'Novo titular' in html
        assert 'Data de efeito' in html
        assert 'Documentos' in html
        assert 'o histórico de pagamentos permanece no contrato' in html
        # não há fluxo de aprovação/efetivação na tela
        # (os formulários "Sair" do menu não contam: só os da tela)
        forms_da_tela = html.count('<form') - html.count('class="form-sair"')
        assert '<form' in html and forms_da_tela == 1

    def test_valores_vem_do_calculo_do_modelo(self, cli, cenario):
        c = cenario['contrato_a']
        _pagar(c, 1)
        resp = cli.post(_url('calcular_cessao', c), {'data_cessao': '2026-01-10'})
        esperado = c.calcular_cessao(date(2026, 1, 10))
        assert resp.context['resultado'] == esperado
        assert resp.context['situacao_parcelas']['pagas'] == 1
        assert resp.context['situacao_parcelas']['abertas_normais'] == c.numero_parcelas - 1

    def test_calcular_taxa_nao_muda_titularidade(self, cli, cenario):
        """Cenário: uma parcela paga e outras em aberto; simular a cessão não
        altera o comprador, nem o pagamento já registrado."""
        c = cenario['contrato_a']
        _pagar(c, 1)
        paga = c.parcelas.get(pago=True)
        antes = _foto_contrato(c)
        cli.post(_url('calcular_cessao', c), {'data_cessao': '2026-01-10'})
        assert _foto_contrato(c) == antes
        paga.refresh_from_db()
        assert paga.pago is True and paga.valor_pago == paga.valor_atual

    def test_taxa_zero_para_percentual_zero_continua_valendo(self, cli, cenario):
        c = cenario['contrato_a']
        c.percentual_cessao = Decimal('0')
        c.save(update_fields=['percentual_cessao'])
        resp = cli.post(_url('calcular_cessao', c), {'data_cessao': '2026-01-10'})
        assert resp.context['resultado']['taxa_cessao'] == Decimal('0.00')


# =============================================================================
# Isolamento por imobiliária
# =============================================================================

@pytest.mark.django_db
class TestIsolamentoSimulacoes:

    @pytest.mark.parametrize('nome,campo', [
        ('calcular_rescisao', 'data_rescisao'),
        ('calcular_cessao', 'data_cessao'),
    ])
    def test_contrato_de_outra_imobiliaria_negado(self, cli, cenario, nome, campo):
        b = cenario['contrato_b']
        assert cli.get(_url(nome, b)).status_code in (403, 404)
        resp = cli.post(_url(nome, b), {campo: '2026-01-10'})
        assert resp.status_code in (403, 404)
        assert b.comprador.nome not in resp.content.decode()

    @pytest.mark.parametrize('nome', ['calcular_rescisao', 'calcular_cessao'])
    def test_view_verifica_acesso_mesmo_sem_middleware(self, rf, cenario, nome):
        """Defesa na própria view (não só no middleware de isolamento)."""
        from django.core.exceptions import PermissionDenied
        from contratos import views
        b = cenario['contrato_b']
        req = rf.get(_url(nome, b))
        req.user = cenario['user']
        view = getattr(views, f'{nome}_view')
        with pytest.raises(PermissionDenied):
            view(req, hid=encode_id(b.pk))

    def test_contrato_da_propria_imobiliaria_liberado(self, cli, cenario):
        a = cenario['contrato_a']
        assert cli.get(_url('calcular_rescisao', a)).status_code == 200
        assert cli.get(_url('calcular_cessao', a)).status_code == 200
