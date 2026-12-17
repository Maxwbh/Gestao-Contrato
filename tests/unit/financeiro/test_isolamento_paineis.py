"""
Isolamento entre imobiliárias nos painéis financeiros (HU-18 e HU-27).

- Painel financeiro, API dos gráficos, lista de parcelas e parcelas do mês
  só mostram e totalizam dados das imobiliárias do usuário; `?imobiliaria=`
  de outra imobiliária não traz nada dela.
- Painel "Conciliação Bancária" restrito ao escopo do usuário.
- Staff/superuser continuam vendo tudo.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.urls import reverse

from financeiro.models import Parcela, StatusBoleto
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ArquivoRetornoFactory,
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    HistoricoPagamentoFactory,
    ImovelFactory,
    ItemRetornoFactory,
    ParcelaFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    """Usuário só da imobiliária A; B é de outro tenant. Cada uma com uma parcela vencida."""
    cache.clear()
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(
        imovel=ImovelFactory(imobiliaria=imob_a),
        comprador=CompradorFactory(nome='Comprador Alfa'),
    )
    contrato_b = ContratoFactory(comprador=CompradorFactory(nome='Comprador Beta'))
    imob_b = contrato_b.imobiliaria
    assert imob_a.pk != imob_b.pk
    conta_a = ContaBancariaFactory(imobiliaria=imob_a)
    conta_b = ContaBancariaFactory(imobiliaria=imob_b)
    vencimento = date.today() - timedelta(days=10)
    parcela_a = ParcelaFactory(
        contrato=contrato_a, data_vencimento=vencimento,
        valor_atual=Decimal('100.00'), valor_boleto=Decimal('100.00'),
        status_boleto=StatusBoleto.GERADO,
    )
    parcela_b = ParcelaFactory(
        contrato=contrato_b, data_vencimento=vencimento,
        valor_atual=Decimal('7500.00'), valor_boleto=Decimal('7500.00'),
        status_boleto=StatusBoleto.GERADO,
    )
    return {
        'user': user, 'imob_a': imob_a, 'imob_b': imob_b,
        'contrato_a': contrato_a, 'contrato_b': contrato_b,
        'conta_a': conta_a, 'conta_b': conta_b,
        'parcela_a': parcela_a, 'parcela_b': parcela_b,
    }


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


def _imobs_das_parcelas(parcelas):
    return {p.contrato.imobiliaria_id for p in parcelas}


@pytest.mark.django_db
class TestDashboardFinanceiroIsolamento:
    def test_totais_e_listas_so_da_imobiliaria_do_usuario(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:dashboard'))
        assert resp.status_code == 200
        ctx = resp.context
        assert ctx['total_contratos'] == 1
        assert ctx['valor_total_contratos'] == cenario['contrato_a'].valor_total
        esperado = sum(
            p.valor_atual for p in Parcela.objects.filter(
                contrato=cenario['contrato_a'], pago=False,
                data_vencimento__lt=date.today(),
            )
        )
        assert ctx['valor_em_atraso'] == esperado
        assert set(ctx['imobiliarias']) == {cenario['imob_a']}
        contratos_atraso = {i['contrato'].pk for i in ctx['contratos_mais_atraso']}
        assert cenario['contrato_b'].pk not in contratos_atraso
        assert cenario['contrato_b'] not in list(ctx['top5_saldo_devedor'])

    def test_imobiliaria_de_outro_tenant_na_querystring_nao_traz_dados(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob_b'].pk})
        assert resp.status_code == 200
        ctx = resp.context
        assert ctx['imobiliaria_selecionada'] is None
        contratos_atraso = {i['contrato'].pk for i in ctx['contratos_mais_atraso']}
        assert cenario['contrato_b'].pk not in contratos_atraso
        assert ctx['total_contratos'] == 1

    def test_superusuario_ve_todas(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        resp = client.get(reverse('financeiro:dashboard'))
        assert resp.context['total_contratos'] == 2
        resp = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob_b'].pk})
        assert resp.context['imobiliaria_selecionada'] == cenario['imob_b']


@pytest.mark.django_db
class TestApiDashboardDadosIsolamento:
    def test_sem_filtro_so_conta_contratos_do_usuario(self, client_a, cenario):
        data = client_a.get(reverse('financeiro:api_dashboard_dados')).json()
        assert sum(data['status_contratos']['data']) == 1

    def test_imobiliaria_de_outro_tenant_retorna_vazio(self, client_a, cenario):
        data = client_a.get(
            reverse('financeiro:api_dashboard_dados'), {'imobiliaria': cenario['imob_b'].pk}
        ).json()
        assert sum(data['status_contratos']['data']) == 0
        assert sum(data['status_parcelas']['data']) == 0

    def test_cache_nao_vaza_entre_escopos(self, client, cenario):
        """Superusuário aquece o cache; o usuário comum não pode receber o resultado dele."""
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        data = client.get(reverse('financeiro:api_dashboard_dados')).json()
        assert sum(data['status_contratos']['data']) == 2
        client.force_login(cenario['user'])
        data = client.get(reverse('financeiro:api_dashboard_dados')).json()
        assert sum(data['status_contratos']['data']) == 1


@pytest.mark.django_db
class TestListarParcelasIsolamento:
    def test_lista_filtros_e_totais_so_do_usuario(self, client_a, cenario):
        resp = client_a.get(reverse('financeiro:listar_parcelas'), {'per_page': 100})
        assert resp.status_code == 200
        ctx = resp.context
        assert _imobs_das_parcelas(ctx['parcelas']) == {cenario['imob_a'].pk}
        assert ctx['total_parcelas'] == Parcela.objects.filter(contrato=cenario['contrato_a']).count()
        assert set(ctx['imobiliarias']) == {cenario['imob_a']}
        assert cenario['contrato_b'].comprador not in list(ctx['compradores'])
        assert cenario['contrato_a'].comprador in list(ctx['compradores'])
        assert set(ctx['contas_bancarias']) == {cenario['conta_a']}

    def test_imobiliaria_de_outro_tenant_na_querystring(self, client_a, cenario):
        resp = client_a.get(
            reverse('financeiro:listar_parcelas'),
            {'status': 'vencidas', 'imobiliaria': cenario['imob_b'].pk},
        )
        assert resp.context['total_parcelas'] == 0
        assert resp.context['valor_total'] == Decimal('0.00')

    def test_superusuario_ve_todas(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        resp = client.get(reverse('financeiro:listar_parcelas'), {'status': 'vencidas', 'per_page': 100})
        assert {cenario['imob_a'].pk, cenario['imob_b'].pk} <= _imobs_das_parcelas(resp.context['parcelas'])


@pytest.mark.django_db
class TestParcelasMesIsolamento:
    def test_so_parcelas_do_usuario(self, client_a, cenario):
        hoje = date.today()
        ParcelaFactory(contrato=cenario['contrato_a'], data_vencimento=hoje.replace(day=1))
        ParcelaFactory(contrato=cenario['contrato_b'], data_vencimento=hoje.replace(day=1))
        resp = client_a.get(reverse('financeiro:parcelas_mes'))
        assert resp.status_code == 200
        assert set(resp.context['imobiliarias']) == {cenario['imob_a']}
        assert _imobs_das_parcelas(resp.context['parcelas']) == {cenario['imob_a'].pk}


@pytest.mark.django_db
class TestConciliacaoIsolamento:
    def test_painel_so_mostra_dados_do_usuario(self, client_a, cenario):
        HistoricoPagamentoFactory(parcela=cenario['parcela_a'])
        HistoricoPagamentoFactory(parcela=cenario['parcela_b'])
        ret_a = ArquivoRetornoFactory(conta_bancaria=cenario['conta_a'])
        ret_b = ArquivoRetornoFactory(conta_bancaria=cenario['conta_b'])
        ItemRetornoFactory(arquivo_retorno=ret_a, parcela=cenario['parcela_a'],
                           erro_processamento='falha A')
        ItemRetornoFactory(arquivo_retorno=ret_b, parcela=cenario['parcela_b'],
                           erro_processamento='falha B')

        resp = client_a.get(reverse('financeiro:dashboard_conciliacao'))
        assert resp.status_code == 200
        ctx = resp.context
        assert set(ctx['imobiliarias']) == {cenario['imob_a']}
        assert _imobs_das_parcelas(ctx['parcelas_pendentes']) == {cenario['imob_a'].pk}
        assert ctx['valor_pendente'] == Decimal('100.00')
        assert {h.parcela_id for h in ctx['historico_recente']} == {cenario['parcela_a'].pk}
        assert list(ctx['arquivos_retorno']) == [ret_a]
        assert {i.parcela_id for i in ctx['itens_erro']} == {cenario['parcela_a'].pk}
        assert 'Comprador Beta' not in resp.content.decode()

    def test_imobiliaria_de_outro_tenant_na_querystring(self, client_a, cenario):
        HistoricoPagamentoFactory(parcela=cenario['parcela_b'])
        resp = client_a.get(reverse('financeiro:dashboard_conciliacao'),
                            {'imobiliaria': cenario['imob_b'].pk})
        assert resp.context['total_pendentes'] == 0
        assert list(resp.context['historico_recente']) == []

    def test_superusuario_ve_todas(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        resp = client.get(reverse('financeiro:dashboard_conciliacao'))
        assert {cenario['imob_a'].pk, cenario['imob_b'].pk} <= _imobs_das_parcelas(
            resp.context['parcelas_pendentes']
        )
