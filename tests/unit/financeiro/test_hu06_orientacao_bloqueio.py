"""
HU-06 (revisão de UX, entrega 3) — bloqueio de boleto por reajuste.

A orientação do detalhe da parcela (ciclo pendente, desde quando) se repete na
lista de parcelas e na geração em lote. Quem pode liberar segue a regra atual,
mantida pelo responsável: qualquer usuário com acesso à imobiliária (inclusive
sem permissão de edição) vê "Resolver reajuste" e pode aplicar o reajuste.
"""
import json
from datetime import date
from decimal import Decimal

import pytest
from dateutil.relativedelta import relativedelta
from django.urls import reverse

from core.hashids_utils import encode_id
from financeiro.models import Parcela, Reajuste
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
    ReajusteFactory, UserFactory,
)


def _garantir_parcelas(contrato, total):
    existentes = set(contrato.parcelas.values_list('numero_parcela', flat=True))
    for i in range(1, total + 1):
        if i not in existentes:
            Parcela.objects.create(
                contrato=contrato, numero_parcela=i,
                data_vencimento=contrato.data_primeiro_vencimento + relativedelta(months=i - 1),
                valor_original=Decimal('1000.00'), valor_atual=Decimal('1000.00'),
            )


def _contrato(imobiliaria, meses, parcelas):
    """Contrato IPCA iniciado há `meses` meses, reajuste anual, sem reajuste aplicado."""
    hoje = date.today()
    contrato = ContratoFactory(
        imovel=ImovelFactory(imobiliaria=imobiliaria),
        numero_parcelas=parcelas, prazo_reajuste_meses=12,
        data_contrato=hoje - relativedelta(months=meses),
        data_primeiro_vencimento=hoje - relativedelta(months=meses - 1),
    )
    _garantir_parcelas(contrato, parcelas)
    return contrato


@pytest.fixture
def imobiliaria(db):
    return ImobiliariaFactory()


@pytest.fixture
def editor(imobiliaria):
    user = UserFactory(first_name='Ana', last_name='Editora')
    AcessoUsuarioFactory(usuario=user, imobiliaria=imobiliaria,
                         contabilidade=imobiliaria.contabilidade, pode_editar=True)
    return user


@pytest.fixture
def leitor(imobiliaria):
    user = UserFactory(first_name='Lia', last_name='Leitora')
    AcessoUsuarioFactory(usuario=user, imobiliaria=imobiliaria,
                         contabilidade=imobiliaria.contabilidade,
                         pode_editar=False, pode_excluir=False)
    return user


@pytest.fixture
def contrato(imobiliaria):
    # 13 meses: ciclo 2 venceu há 1 mês e não foi aplicado.
    return _contrato(imobiliaria, meses=13, parcelas=24)


def _parcela(contrato, numero):
    return contrato.parcelas.get(numero_parcela=numero)


@pytest.mark.django_db
class TestDetalheParcela:
    def test_quem_pode_ve_resolver_e_acoes_disponiveis(self, client, editor, contrato):
        client.force_login(editor)
        p = _parcela(contrato, 13)
        resp = client.get(reverse('financeiro:detalhe_parcela', kwargs={'hid': encode_id(p.pk)}))
        assert resp.status_code == 200
        o = resp.context['orientacao_bloqueio']
        assert o['ciclo'] == 2 and o['pode_liberar'] is True
        html = resp.content.decode()
        assert 'Resolver reajuste do ciclo 2' in html
        assert reverse('financeiro:aplicar_reajuste', args=[contrato.pk]) in html
        assert 'Continuam disponíveis' in html
        assert 'registrar o pagamento manualmente' in html

    def test_acesso_sem_edicao_tambem_resolve(self, client, editor, leitor, contrato):
        """Regra atual mantida: acesso à imobiliária basta para aplicar."""
        client.force_login(leitor)
        p = _parcela(contrato, 13)
        resp = client.get(reverse('financeiro:detalhe_parcela', kwargs={'hid': encode_id(p.pk)}))
        o = resp.context['orientacao_bloqueio']
        assert o['pode_liberar'] is True
        assert 'Resolver reajuste do ciclo 2' in resp.content.decode()

    def test_sem_acesso_nao_resolve(self, imobiliaria, editor, contrato):
        from financeiro.services.bloqueio_reajuste import orientacao_parcela
        estranho = UserFactory(is_staff=False, is_superuser=False)
        o = orientacao_parcela(estranho, _parcela(contrato, 13))
        assert o['pode_liberar'] is False
        assert 'Ana Editora' in o['responsaveis']

    def test_parcela_do_ciclo_1_sem_orientacao(self, client, editor, contrato):
        client.force_login(editor)
        p = _parcela(contrato, 3)
        resp = client.get(reverse('financeiro:detalhe_parcela', kwargs={'hid': encode_id(p.pk)}))
        assert resp.context.get('orientacao_bloqueio') is None
        assert 'id="alertBloqueioReajuste"' not in resp.content.decode()


@pytest.mark.django_db
class TestListaParcelas:
    def test_lista_marca_bloqueio_e_ciclo_antes_de_gerar(self, client, editor, contrato):
        client.force_login(editor)
        resp = client.get(reverse('financeiro:listar_parcelas'), {'contrato': contrato.pk, 'per_page': 50})
        assert resp.status_code == 200
        orient = resp.context['orientacoes_bloqueio']
        assert [(o['contrato'].pk, o['ciclo'], o['pode_liberar']) for o in orient] == [(contrato.pk, 2, True)]
        por_numero = {p.numero_parcela: p.orientacao_bloqueio for p in resp.context['parcelas']}
        assert por_numero[13]['ciclo'] == 2
        assert por_numero[24]['ciclo'] == 2
        assert por_numero[12] is None
        html = resp.content.decode()
        assert 'alertBloqueiosReajuste' in html
        assert 'bloqueio_ciclo: 2' in html
        assert 'Resolver reajuste do ciclo 2' in html


    def test_liberacao_so_das_parcelas_elegiveis(self, client, editor, imobiliaria):
        """Cenário: regularizar o ciclo 2 libera só o ciclo 2; o ciclo 3, já
        vencido, continua bloqueado."""
        contrato = _contrato(imobiliaria, meses=25, parcelas=36)
        client.force_login(editor)
        url = reverse('financeiro:listar_parcelas')

        resp = client.get(url, {'contrato': contrato.pk, 'per_page': 100})
        antes = {p.numero_parcela: p.orientacao_bloqueio for p in resp.context['parcelas']}
        assert antes[13]['ciclo'] == 2 and antes[30]['ciclo'] == 2  # cascata: ciclo 2 primeiro

        ReajusteFactory(contrato=contrato, ciclo=2, aplicado=True,
                        parcela_inicial=13, parcela_final=24)
        resp = client.get(url, {'contrato': contrato.pk, 'per_page': 100})
        depois = {p.numero_parcela: p.orientacao_bloqueio for p in resp.context['parcelas']}
        assert all(depois[n] is None for n in range(1, 25))
        assert all(depois[n]['ciclo'] == 3 for n in range(25, 37))
        assert [o['ciclo'] for o in resp.context['orientacoes_bloqueio']] == [3]


@pytest.mark.django_db
class TestGeracaoEmLote:
    def _get(self, client):
        hoje = date.today()
        return client.get(reverse('financeiro:boletos_painel'), {'mes': hoje.month, 'ano': hoje.year})

    def test_painel_indica_ciclo_e_resolver(self, client, editor, contrato):
        client.force_login(editor)
        resp = self._get(client)
        assert resp.status_code == 200
        html = resp.content.decode()
        assert 'alertBloqueiosReajusteLote' in html
        assert 'ciclo 2 pendente desde' in html
        assert 'Resolver reajuste do ciclo 2' in html
        assert reverse('financeiro:aplicar_reajuste', args=[contrato.pk]) in html

@pytest.mark.django_db
class TestPermissaoAplicarReajuste:
    """Regra atual mantida: quem tem acesso à imobiliária aplica o reajuste,
    com ou sem permissão de edição."""

    def test_acesso_sem_edicao_aplica_reajuste(self, client, leitor, contrato):
        client.force_login(leitor)
        resp = client.post(reverse('financeiro:aplicar_reajuste_informado_lote'),
                           data=json.dumps({'contrato_ids': [contrato.pk], 'percentual_informado': '4.5'}),
                           content_type='application/json')
        resultado = resp.json()['resultados'][0]
        assert 'permissão' not in (resultado.get('erro') or '')
        assert resultado['sucesso'] is True
        assert Reajuste.objects.filter(contrato=contrato, ciclo=2, aplicado=True).exists()
