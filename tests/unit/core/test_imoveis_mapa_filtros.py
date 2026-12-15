"""
HU-22 (revisão de UX) — mapa e lista de imóveis com os mesmos filtros.

Os filtros (loteamento, situação, quadra, lote, área, preço, localização) são
aplicados no servidor sobre a mesma consulta para as duas visões; a visão aberta
e os filtros ficam na URL; lotes sem coordenadas são identificados; e o
isolamento por imobiliária vale para lista, mapa e busca.
"""
from decimal import Decimal

import pytest
from django.urls import reverse

from tests.fixtures.factories import (
    AcessoUsuarioFactory, ImobiliariaFactory, ImovelFactory,
)

URL = 'core:listar_imoveis'


def _coord(i):
    return {'latitude': Decimal('-19.46') - Decimal(i) / 1000, 'longitude': Decimal('-44.24')}


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory()
    imob = acesso.imobiliaria
    outra = ImobiliariaFactory()
    lotes = {
        'a13': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Quadra A Lote 13',
                             disponivel=True, area=Decimal('300'), valor=Decimal('90000'), **_coord(1)),
        'a130': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Quadra A Lote 130',
                              disponivel=True, area=Decimal('450'), valor=Decimal('150000'), **_coord(2)),
        'b05': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Qd 02 Lt 05',
                             disponivel=False, area=Decimal('360'), valor=Decimal('120000'), **_coord(3)),
        'sem_coord': ImovelFactory(imobiliaria=imob, loteamento='Jardim Sul', identificacao='Quadra C Lote 7',
                                   disponivel=True, area=Decimal('360'), valor=Decimal('110000'),
                                   latitude=None, longitude=None),
        'norte': ImovelFactory(imobiliaria=imob, loteamento='Jardim Norte', identificacao='Quadra A Lote 13',
                               disponivel=True, area=Decimal('360'), valor=Decimal('100000'), **_coord(5)),
        # Outra imobiliária: mesmo loteamento e mesma quadra/lote — nunca pode aparecer.
        'alheio': ImovelFactory(imobiliaria=outra, loteamento='Jardim Sul', identificacao='Quadra A Lote 13',
                                disponivel=True, area=Decimal('300'), valor=Decimal('90000'), **_coord(6)),
        'alheio_sem': ImovelFactory(imobiliaria=outra, loteamento='Jardim Sul', identificacao='Quadra C Lote 8',
                                    disponivel=True, latitude=None, longitude=None),
    }
    return {'usuario': acesso.usuario, 'imob': imob, 'outra': outra, 'lotes': lotes}


def _get(client, cenario, **params):
    client.force_login(cenario['usuario'])
    resp = client.get(reverse(URL), params)
    assert resp.status_code == 200
    return resp


def _ids_lista(resp):
    return {im.pk for im in resp.context['imoveis']}


def _ids_mapa(resp):
    return {im.pk for im in resp.context['todos_imoveis_mapa']}


@pytest.mark.django_db
class TestMesmosFiltrosListaEMapa:
    def test_loteamento_e_situacao_batem_entre_lista_e_mapa(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, loteamento='Jardim Sul', disponivel='true')

        assert _ids_lista(resp) == {lt['a13'].pk, lt['a130'].pk, lt['sem_coord'].pk}
        # Mapa = mesmos imóveis da lista que têm coordenadas.
        assert _ids_mapa(resp) == {lt['a13'].pk, lt['a130'].pk}
        assert resp.context['total_imoveis'] == 3
        assert resp.context['imoveis_com_coordenadas'] == 2
        assert resp.context['imoveis_sem_coordenadas'] == 1
        assert resp.context['imoveis_disponiveis'] == 3
        assert resp.context['imoveis_vendidos'] == 0
        assert resp.context['filtros_ativos'] == ['Loteamento: Jardim Sul', 'Situação: Disponível']

    def test_trocar_de_visao_preserva_filtros(self, client, cenario):
        filtros = {'loteamento': 'Jardim Sul', 'disponivel': 'false'}
        lista = _get(client, cenario, visao='lista', **filtros)
        mapa = _get(client, cenario, visao='mapa', **filtros)

        assert lista.context['visao'] == 'lista'
        assert mapa.context['visao'] == 'mapa'
        assert _ids_lista(lista) == _ids_lista(mapa) == {cenario['lotes']['b05'].pk}
        assert _ids_mapa(lista) == _ids_mapa(mapa)
        assert lista.context['total_imoveis'] == mapa.context['total_imoveis'] == 1
        assert lista.context['filtros_ativos'] == mapa.context['filtros_ativos']
        # Os filtros vão no formulário/links, a visão vai num campo próprio.
        assert lista.context['filtros_query'] == mapa.context['filtros_query']
        html = mapa.content.decode()
        assert 'name="visao" id="campoVisao" value="mapa"' in html
        assert '<option value="Jardim Sul" selected>' in html
        assert 'id="mapa" role="tabpanel"' in html and 'tab-pane fade show active" id="mapa"' in html

    def test_paginacao_conta_o_mesmo_total(self, client, cenario):
        resp = _get(client, cenario, loteamento='Jardim Sul', per_page='2')
        assert resp.context['paginator'].count == resp.context['total_imoveis'] == 4
        assert len(resp.context['imoveis']) == 2
        assert resp.context['imoveis_com_coordenadas'] == 3  # mapa não é paginado


@pytest.mark.django_db
class TestBuscaQuadraLote:
    def test_quadra_e_lote_exatos(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, quadra='a', lote='13')
        # 'Lote 13' não pega 'Lote 130'; dois loteamentos do usuário têm Quadra A Lote 13.
        assert _ids_lista(resp) == {lt['a13'].pk, lt['norte'].pk}
        assert _ids_mapa(resp) == {lt['a13'].pk, lt['norte'].pk}

    def test_abreviacoes_e_zeros_a_esquerda(self, client, cenario):
        lt = cenario['lotes']
        assert _ids_lista(_get(client, cenario, quadra='2', lote='5')) == {lt['b05'].pk}
        assert _ids_lista(_get(client, cenario, quadra='02', lote='005')) == {lt['b05'].pk}

    def test_codigo_invalido_vira_erro_e_nao_filtra(self, client, cenario):
        resp = _get(client, cenario, lote='13%')
        assert 'lote' in resp.context['filtro_form'].errors
        assert resp.context['total_imoveis'] == 5

    def test_busca_textual_por_termos(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, search='quadra lote 130')
        assert _ids_lista(resp) == {lt['a130'].pk}


@pytest.mark.django_db
class TestAreaPrecoELocalizacao:
    def test_faixa_de_area_e_preco(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, area_min='350', area_max='400', valor_max='115000')
        assert _ids_lista(resp) == {lt['sem_coord'].pk, lt['norte'].pk}
        assert _ids_mapa(resp) == {lt['norte'].pk}

    def test_minimo_maior_que_maximo_e_erro(self, client, cenario):
        resp = _get(client, cenario, valor_min='200000', valor_max='100000')
        assert 'valor_max' in resp.context['filtro_form'].errors
        assert 'O preço máximo deve ser maior ou igual ao mínimo.' in resp.content.decode()

    def test_lotes_sem_coordenadas_identificados(self, client, cenario):
        lt = cenario['lotes']
        resp = _get(client, cenario, loteamento='Jardim Sul')
        html = resp.content.decode()
        assert resp.context['imoveis_sem_coordenadas'] == 1
        assert 'Sem localização no mapa' in html
        assert 'não aparece no mapa por estar sem localização' in html
        assert 'localizacao=sem' in resp.context['sem_coordenadas_query']

        so_sem = _get(client, cenario, loteamento='Jardim Sul', localizacao='sem')
        assert _ids_lista(so_sem) == {lt['sem_coord'].pk}
        assert _ids_mapa(so_sem) == set()

    def test_situacao_em_texto_na_lista(self, client, cenario):
        html = _get(client, cenario, loteamento='Jardim Sul').content.decode()
        assert 'Disponível' in html and 'Vendido' in html
        assert 'Situação' in html


@pytest.mark.django_db
class TestIsolamentoNosFiltros:
    def test_lote_de_outra_imobiliaria_nunca_aparece(self, client, cenario):
        alheios = {cenario['lotes']['alheio'].pk, cenario['lotes']['alheio_sem'].pk}
        for params in (
            {}, {'loteamento': 'Jardim Sul'}, {'quadra': 'A', 'lote': '13'},
            {'search': 'Quadra'}, {'localizacao': 'sem'}, {'area_max': '300'},
        ):
            resp = _get(client, cenario, **params)
            assert not (_ids_lista(resp) | _ids_mapa(resp)) & alheios, params
            assert 'Quadra C Lote 8' not in resp.content.decode()

    def test_imobiliaria_fora_do_escopo_na_url(self, client, cenario):
        resp = _get(client, cenario, imobiliaria=cenario['outra'].pk)
        assert 'imobiliaria' in resp.context['filtro_form'].errors
        alheios = {cenario['lotes']['alheio'].pk, cenario['lotes']['alheio_sem'].pk}
        assert not (_ids_lista(resp) | _ids_mapa(resp)) & alheios
        assert resp.context['total_imoveis'] == 5

    def test_loteamentos_do_filtro_so_do_escopo(self, client, cenario):
        outro = ImovelFactory(imobiliaria=cenario['outra'], loteamento='Só Alheio')
        resp = _get(client, cenario)
        assert resp.context['loteamentos'] == ['Jardim Norte', 'Jardim Sul']
        resp = _get(client, cenario, loteamento='Só Alheio')
        assert 'loteamento' in resp.context['filtro_form'].errors
        assert outro.pk not in _ids_lista(resp)


@pytest.mark.django_db
class TestLoteamentoDetalheFiltro:
    def test_filtro_de_situacao_vale_para_o_mapa(self, client, cenario):
        client.force_login(cenario['usuario'])
        url = reverse('core:loteamento_detalhe', kwargs={'nome': 'Jardim Sul'})
        resp = client.get(url, {'disponivel': 'false'})
        assert resp.status_code == 200
        assert [im.pk for im in resp.context['imoveis']] == [cenario['lotes']['b05'].pk]
        assert [im.pk for im in resp.context['imoveis_mapa']] == [cenario['lotes']['b05'].pk]

    def test_lotes_sem_coordenadas_sinalizados(self, client, cenario):
        client.force_login(cenario['usuario'])
        url = reverse('core:loteamento_detalhe', kwargs={'nome': 'Jardim Sul'})
        resp = client.get(url)
        assert resp.context['sem_coordenadas'] == 1
        assert resp.context['total_filtrado'] == 4
        assert 'Sem localização' in resp.content.decode()
