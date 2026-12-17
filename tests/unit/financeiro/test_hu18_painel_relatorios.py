"""
HU-18 — Painel e relatórios (revisão de UX, entrega 4).

Cenário da revisão: selecionar uma imobiliária e uma competência; a soma dos
registros detalhados bate com o painel e com a exportação, com os mesmos filtros.
Aceite: abrir o valor vencido, conferir as parcelas e voltar à mesma
imobiliária e competência.

Também cobre o bug 42 (totais de "A pagar" e "Pagas" vazios: o template lia
`totalizadores` e o serviço devolve `totalizador`) e a exportação que ignorava
filtros aplicados na tela (situação da posição, imobiliária da previsão).
"""
import csv
import io
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from dateutil.relativedelta import relativedelta
from django.urls import reverse
from django.utils import timezone

from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContratoFactory,
    ImovelFactory,
    ParcelaFactory,
    SuperUserFactory,
    UserFactory,
)


def _contrato_sem_parcelas(imobiliaria, **kw):
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imobiliaria), **kw)
    contrato.parcelas.all().delete()
    return contrato


@pytest.fixture
def cenario(db):
    """
    Usuário só da imobiliária A. Competência = mês passado (todas as parcelas
    dela já venceram). B é de outra imobiliária, com parcela na mesma competência.
    """
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    hoje = timezone.now().date()
    comp = (hoje.replace(day=1) - relativedelta(months=1))
    contrato_a = _contrato_sem_parcelas(imob_a)
    contrato_b = _contrato_sem_parcelas(ContratoFactory().imobiliaria)

    def parcela(contrato, n, venc, valor, **kw):
        return ParcelaFactory(contrato=contrato, numero_parcela=n, data_vencimento=venc,
                              valor_original=Decimal(valor), valor_atual=Decimal(valor), **kw)

    parcela(contrato_a, 1, comp + timedelta(days=4), '1000.00')
    parcela(contrato_a, 2, comp + timedelta(days=9), '2500.00')
    parcela(contrato_a, 3, comp + timedelta(days=14), '1000.00', pago=True,
            valor_pago=Decimal('1100.00'), data_pagamento=comp + timedelta(days=20))
    # Vencida de outra competência (entra só no vencido da carteira)
    parcela(contrato_a, 4, comp - relativedelta(months=1), '700.00')
    # Outra imobiliária, mesma competência: nunca entra
    parcela(contrato_b, 1, comp + timedelta(days=4), '9999.00')
    return {'user': user, 'imob_a': imob_a, 'imob_b': contrato_b.imobiliaria,
            'contrato_a': contrato_a, 'contrato_b': contrato_b, 'comp': comp, 'hoje': hoje}


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


def _painel(client_a, cenario, imobiliaria=None):
    comp = cenario['comp']
    params = {'imobiliaria': (imobiliaria or cenario['imob_a']).pk,
              'mes': comp.month, 'ano': comp.year}
    resp = client_a.get(reverse('financeiro:dashboard'), params)
    assert resp.status_code == 200
    return resp, {i['chave']: i for i in resp.context['indicadores']}


@pytest.mark.django_db
class TestPainelCompetencia:

    def test_indicadores_da_imobiliaria_e_competencia(self, client_a, cenario):
        resp, ind = _painel(client_a, cenario)
        assert resp.context['competencia']['mes'] == cenario['comp'].month
        # D32: vencidos pelo valor atualizado (principal + multa + juros de hoje)
        for chave, principal in (('vencido_competencia', '3500.00'),
                                 ('vencido_carteira', '4200.00')):
            comp = ind[chave]['composicao']
            assert comp.principal == Decimal(principal)
            assert comp.multa > 0 and comp.juros > 0
            assert ind[chave]['valor'] == comp.total == comp.principal + comp.multa + comp.juros
        assert ind['esperado_competencia']['valor'] == Decimal('4500.00')
        assert ind['recebido_competencia']['valor'] == Decimal('1100.00')
        # Período, fórmula e data do cálculo visíveis
        html = resp.content.decode()
        assert 'Calculado em' in html
        assert 'Como é calculado' in html
        assert ind['vencido_competencia']['formula']

    def test_imobiliaria_de_outro_tenant_e_ignorada(self, client_a, cenario):
        resp, ind = _painel(client_a, cenario, imobiliaria=cenario['imob_b'])
        assert resp.context['imobiliaria_selecionada'] is None
        assert ind['vencido_competencia']['composicao'].principal == Decimal('3500.00')

    def test_competencia_invalida_mostra_aviso_e_usa_a_atual(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:dashboard'), {'mes': '13', 'ano': '2026'})
        assert resp.status_code == 200
        assert resp.context['erro_competencia']
        assert resp.context['competencia']['mes'] == cenario['hoje'].month

    def test_abrir_vencido_conferir_e_voltar(self, client_a, cenario):
        """Aceite: o detalhe soma o mesmo valor e volta ao mesmo painel."""
        resp, ind = _painel(client_a, cenario)
        link = ind['vencido_competencia']['link']
        lista = client_a.get(link)
        assert lista.status_code == 200
        assert lista.context['total_parcelas'] == 2
        assert lista.context['valor_total'] == ind['vencido_competencia']['composicao'].principal
        assert lista.context['vencidas_atualizado'].total == ind['vencido_competencia']['valor']
        voltar = lista.context['voltar_painel']
        assert voltar == resp.wsgi_request.get_full_path()
        q = parse_qs(urlparse(voltar).query)
        assert q['imobiliaria'] == [str(cenario['imob_a'].pk)]
        assert q['mes'] == [str(cenario['comp'].month)]
        assert q['ano'] == [str(cenario['comp'].year)]
        assert 'Voltar ao painel' in lista.content.decode()

    def test_recebido_bate_com_a_lista_de_pagas(self, client_a, cenario):
        _, ind = _painel(client_a, cenario)
        lista = client_a.get(ind['recebido_competencia']['link'])
        assert lista.context['valor_pago_total'] == ind['recebido_competencia']['valor']

    def test_painel_relatorio_e_exportacao_batem(self, client_a, cenario):
        """Cenário: mesmos filtros → mesma soma no painel, no relatório e no CSV."""
        _, ind = _painel(client_a, cenario)
        principal = ind['vencido_competencia']['composicao'].principal
        comp = cenario['comp']
        fim = comp + relativedelta(months=1) - timedelta(days=1)
        filtros = {'imobiliaria': cenario['imob_a'].pk, 'status': 'vencidas',
                   'data_inicio': comp.isoformat(), 'data_fim': fim.isoformat()}
        rel = client_a.get(reverse('financeiro:relatorio_prestacoes_a_pagar'), filtros)
        tot = rel.context['relatorio']['totalizador']
        assert tot.total_parcelas == 2
        assert tot.valor_principal == principal

        exp = client_a.get(reverse('financeiro:exportar_relatorio', args=['prestacoes_a_pagar']),
                           {**filtros, 'formato': 'csv'})
        linhas = list(csv.DictReader(io.StringIO(exp.content.decode())))
        assert len(linhas) == 2
        assert sum(Decimal(r['Valor Atual']) for r in linhas) == principal
        # O link de exportação da tela leva exatamente os mesmos filtros
        assert 'status=vencidas' in rel.context['filtros_qs']


@pytest.mark.django_db
class TestVoltarSoInterno:

    @pytest.mark.parametrize('voltar', ['https://exemplo.invalid/', '//exemplo.invalid/x', 'javascript:alert(1)'])
    def test_voltar_externo_e_descartado(self, client_a, voltar):
        resp = client_a.get(reverse('financeiro:listar_parcelas'), {'voltar': voltar})
        assert resp.status_code == 200
        assert resp.context['voltar_painel'] == ''


@pytest.mark.django_db
class TestTotaisRelatorios:
    """Bug 42: os totais apareciam vazios/zerados."""

    def test_totais_a_pagar_aparecem(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:relatorio_prestacoes_a_pagar'),
                            {'imobiliaria': cenario['imob_a'].pk})
        html = resp.content.decode()
        assert 'id="tot-parcelas">3<' in html
        assert 'R$ 4.200,00' in html  # valor das parcelas, sem encargos
        assert 'Gerado em' in html

    def test_totais_pagas_aparecem(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:relatorio_prestacoes_pagas'),
                            {'imobiliaria': cenario['imob_a'].pk})
        html = resp.content.decode()
        assert 'R$ 1.100,00' in html

    def test_situacao_a_vencer_filtra(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:relatorio_prestacoes_a_pagar'),
                            {'imobiliaria': cenario['imob_a'].pk, 'status': 'a_vencer'})
        assert resp.context['relatorio']['totalizador'].total_parcelas == 0

    def test_juros_e_multa_em_centavos(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:relatorio_prestacoes_a_pagar'),
                            {'imobiliaria': cenario['imob_a'].pk})
        for item in resp.context['relatorio']['itens']:
            assert item.valor_juros == item.valor_juros.quantize(Decimal('0.01'))
            assert item.valor_multa == item.valor_multa.quantize(Decimal('0.01'))
            assert item.valor_total == item.valor_atual + item.valor_juros + item.valor_multa - item.valor_desconto


@pytest.mark.django_db
class TestExportacaoComFiltrosDaTela:

    def test_posicao_exporta_com_o_filtro_de_situacao(self, client, cenario):
        client.force_login(SuperUserFactory())
        url = reverse('financeiro:exportar_relatorio', args=['posicao_contratos'])
        todos = client.get(url, {'formato': 'csv'}).content.decode()
        assert cenario['contrato_a'].numero_contrato in todos
        quitados = client.get(url, {'formato': 'csv', 'status': 'QUITADO'}).content.decode()
        assert cenario['contrato_a'].numero_contrato not in quitados
        tela = client.get(reverse('financeiro:relatorio_posicao_contratos'), {'status': 'QUITADO'})
        assert tela.context['relatorio']['totalizadores']['total_contratos'] == 0

    def test_previsao_exporta_so_a_imobiliaria_filtrada(self, client, cenario):
        client.force_login(SuperUserFactory())
        params = {'dias': 3650, 'imobiliaria': cenario['imob_a'].pk}
        tela = client.get(reverse('financeiro:relatorio_previsao_reajustes'), params)
        numeros = {i['contrato_numero'] for i in tela.context['relatorio']['itens']}
        assert cenario['contrato_b'].numero_contrato not in numeros
        assert tela.context['relatorio']['totalizadores']['total_contratos'] == len(numeros)
        exp = client.get(reverse('financeiro:exportar_relatorio', args=['previsao_reajustes']),
                         {**params, 'formato': 'csv'}).content.decode()
        assert cenario['contrato_b'].numero_contrato not in exp
        for numero in numeros:
            assert numero in exp


@pytest.mark.django_db
class TestDashboardGeral:

    def test_recebido_no_mes_bate_com_relatorio_de_pagas(self, client_a, cenario):
        hoje = cenario['hoje']
        contrato = cenario['contrato_a']
        ParcelaFactory(contrato=contrato, numero_parcela=50, data_vencimento=hoje - relativedelta(months=3),
                       pago=True, valor_pago=Decimal('321.45'), data_pagamento=hoje)
        from django.core.cache import cache
        cache.clear()
        resp = client_a.get(reverse('core:dashboard'))
        assert resp.status_code == 200
        assert resp.context['calculado_em'] is not None
        assert resp.context['valor_recebido_mes'] == '321,45'
        rel = client_a.get(reverse('financeiro:relatorio_prestacoes_pagas'), {
            'data_inicio': resp.context['inicio_mes'].isoformat(),
            'data_fim': resp.context['fim_mes'].isoformat(),
        })
        assert rel.context['relatorio']['totalizador'].valor_total == Decimal('321.45')
