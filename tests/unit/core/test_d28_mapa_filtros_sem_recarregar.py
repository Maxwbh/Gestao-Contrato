"""
D28 (HU-22) — filtros do mapa no servidor, combináveis, isolados por
imobiliária e aplicados sem recarregar a página inteira.

A página pede `formato=json` com os mesmos parâmetros do formulário: a resposta
traz os marcadores do mapa, a lista (fragmento HTML), o resumo e a URL que deve
ficar no navegador. O mapa não é reenquadrado (posição e zoom mantidos).
"""
from decimal import Decimal

import pytest
from django.urls import reverse

from tests.unit.core.test_imoveis_mapa_filtros import cenario  # noqa: F401  (fixture)
from tests.fixtures.factories import ImovelFactory

URL = 'core:listar_imoveis'
pytestmark = pytest.mark.django_db


def _json(client, cenario, **params):
    client.force_login(cenario['usuario'])
    resp = client.get(reverse(URL), {**params, 'formato': 'json'})
    assert resp.status_code == 200
    assert resp['Content-Type'].startswith('application/json')
    return resp.json()


def _ids(dados):
    return {m['id'] for m in dados['imoveis']}


class TestFiltrosCombinados:
    def test_todos_os_filtros_juntos(self, client, cenario):
        lt = cenario['lotes']
        d = _json(client, cenario, loteamento='Jardim Sul', disponivel='true', quadra='A',
                  area_min='200', area_max='400', valor_min='50000', valor_max='100000',
                  localizacao='com', search='Lote')
        assert d['ok'] is True
        assert _ids(d) == {lt['a13'].pk}
        assert d['total'] == d['com_coordenadas'] == 1
        assert d['sem_coordenadas'] == 0
        assert len(d['filtros_ativos']) == 9

    @pytest.mark.parametrize('params, esperados', [
        ({'loteamento': 'Jardim Sul', 'disponivel': 'false'}, {'b05'}),
        ({'quadra': 'A', 'lote': '13'}, {'a13', 'norte'}),
        ({'quadra': 'A', 'lote': '13', 'loteamento': 'Jardim Norte'}, {'norte'}),
        ({'disponivel': 'true', 'area_min': '400'}, {'a130'}),
        ({'valor_max': '110000', 'localizacao': 'sem'}, {'sem_coord'}),
        ({'valor_max': '110000', 'localizacao': 'com'}, {'a13', 'norte'}),
    ])
    def test_combinacoes_batem_entre_lista_e_mapa(self, client, cenario, params, esperados):
        lt = cenario['lotes']
        ids = {lt[k].pk for k in esperados}
        d = _json(client, cenario, **params)
        com_coord = {pk for pk in ids if lt_por_pk(lt, pk).latitude is not None}
        assert _ids(d) == com_coord
        assert d['total'] == len(ids)
        # a lista (fragmento) traz os mesmos imóveis
        for pk in ids:
            assert f'id="imovel-{pk}"' in d['html_lista']


def lt_por_pk(lotes, pk):
    return next(im for im in lotes.values() if im.pk == pk)


class TestIsolamentoNoServidor:
    def test_marcadores_nunca_de_outra_imobiliaria(self, client, cenario):
        alheios = {cenario['lotes']['alheio'].pk, cenario['lotes']['alheio_sem'].pk}
        for params in ({}, {'loteamento': 'Jardim Sul'}, {'quadra': 'A', 'lote': '13'},
                       {'localizacao': 'sem'}, {'search': 'Quadra C'}):
            d = _json(client, cenario, **params)
            assert not _ids(d) & alheios, params
            assert 'Quadra C Lote 8' not in d['html_lista']

    def test_imobiliaria_forjada_e_recusada(self, client, cenario):
        d = _json(client, cenario, imobiliaria=cenario['outra'].pk)
        assert d['ok'] is False and 'imobiliaria' in d['erros']
        assert cenario['lotes']['alheio'].pk not in _ids(d)
        assert d['total'] == 5   # nunca amplia: continua só o escopo do usuário

    def test_loteamento_so_de_outra_imobiliaria_e_recusado(self, client, cenario):
        ImovelFactory(imobiliaria=cenario['outra'], loteamento='Só Alheio',
                      latitude=Decimal('-19.4'), longitude=Decimal('-44.2'))
        d = _json(client, cenario, loteamento='Só Alheio')
        assert d['ok'] is False and 'loteamento' in d['erros']
        assert all(m['loteamento'] != 'Só Alheio' for m in d['imoveis'])

    def test_sem_login_nao_devolve_dados(self, client):
        resp = client.get(reverse(URL), {'formato': 'json'})
        assert resp.status_code == 302


class TestAtualizacaoSemRecarregar:
    def test_resposta_traz_fragmentos_e_nao_a_pagina(self, client, cenario):
        d = _json(client, cenario, loteamento='Jardim Sul')
        for chave in ('html_lista', 'html_resumo', 'html_avisos_mapa'):
            assert '<html' not in d[chave] and '<body' not in d[chave]
        assert 'imóveis encontrados' in d['html_resumo']
        assert 'sem localização' in d['html_avisos_mapa']
        m = d['imoveis'][0]
        assert set(m) >= {'id', 'lat', 'lng', 'nome', 'disponivel', 'editUrl', 'poligonoUrl'}
        assert isinstance(m['lat'], float)

    def test_url_reflete_os_filtros_sem_o_formato(self, client, cenario):
        d = _json(client, cenario, loteamento='Jardim Sul', disponivel='true', visao='mapa')
        assert d['url'].startswith('?')
        assert 'loteamento=Jardim+Sul' in d['url'] and 'disponivel=true' in d['url']
        assert 'visao=mapa' in d['url'] and 'formato' not in d['url']

    def test_url_guarda_a_pagina(self, client, cenario):
        d = _json(client, cenario, per_page='2', page='2')
        assert 'page=2' in d['url']
        d = _json(client, cenario, per_page='2')
        assert '&page=' not in d['url']

    def test_pagina_usa_os_mesmos_dados_e_nao_reenquadra(self, client, cenario):
        client.force_login(cenario['usuario'])
        html = client.get(reverse(URL), {'loteamento': 'Jardim Sul'}).content.decode()
        d = client.get(reverse(URL), {'loteamento': 'Jardim Sul', 'formato': 'json'}).json()
        # carga inicial e atualização usam a mesma estrutura de dados
        assert 'id="imoveisMapaDados"' in html
        for m in d['imoveis']:
            assert f'"id": {m["id"]}' in html
        # o formulário é interceptado e a atualização não chama fitBounds
        assert "params.set('formato', 'json')" in html
        trecho = html[html.index('function aplicarResultadoFiltros'):]
        trecho = trecho[:trecho.index('\n}\n')]
        assert 'map.fitBounds' not in trecho and 'map.setView' not in trecho
        assert 'enquadrarMapa(' not in trecho
        assert 'id="btnEnquadrar"' in html
        # sem JavaScript o formulário continua sendo um GET normal
        assert '<form method="get" id="formFiltrosImoveis"' in html

    def test_pagina_normal_continua_html(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse(URL), {'loteamento': 'Jardim Sul'})
        assert resp['Content-Type'].startswith('text/html')
        assert 'formato=json' not in resp.context['filtros_query']
