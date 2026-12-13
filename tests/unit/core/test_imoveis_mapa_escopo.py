"""
HU-22 — Mapa de imóveis e página do loteamento respeitam o escopo de
imobiliárias do usuário (isolamento multi-tenant).
"""
from decimal import Decimal

import pytest
from django.urls import reverse

from tests.fixtures.factories import (
    AcessoUsuarioFactory, ImobiliariaFactory, ImovelFactory, SuperUserFactory,
)


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory()
    imob_outra = ImobiliariaFactory()
    meu = ImovelFactory(
        imobiliaria=acesso.imobiliaria, loteamento='Jardim Comum', identificacao='Meu Lote',
        latitude=Decimal('-19.46'), longitude=Decimal('-44.24'),
    )
    alheio = ImovelFactory(
        imobiliaria=imob_outra, loteamento='Jardim Comum', identificacao='Lote Alheio',
        latitude=Decimal('-19.47'), longitude=Decimal('-44.25'),
    )
    so_alheio = ImovelFactory(
        imobiliaria=imob_outra, loteamento='Residencial Alheio', identificacao='Outro Alheio',
        latitude=Decimal('-19.48'), longitude=Decimal('-44.26'),
    )
    return {
        'usuario': acesso.usuario, 'imob_outra': imob_outra,
        'meu': meu, 'alheio': alheio, 'so_alheio': so_alheio,
    }


@pytest.mark.django_db
class TestMapaImoveisEscopo:
    def test_lista_e_mapa_so_com_imoveis_do_usuario(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:listar_imoveis'))

        assert resp.status_code == 200
        assert list(resp.context['imoveis']) == [cenario['meu']]
        assert resp.context['todos_imoveis_mapa'] == [cenario['meu']]
        assert resp.context['total_imoveis'] == 1
        assert resp.context['loteamentos'] == ['Jardim Comum']
        assert cenario['imob_outra'] not in list(resp.context['imobiliarias'])

    def test_superuser_ve_todos(self, client, cenario):
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('core:listar_imoveis'))
        assert resp.context['total_imoveis'] == 3


@pytest.mark.django_db
class TestLoteamentoDetalheEscopo:
    def test_loteamento_compartilhado_mostra_so_os_lotes_do_usuario(self, client, cenario):
        client.force_login(cenario['usuario'])
        url = reverse('core:loteamento_detalhe', kwargs={'nome': 'Jardim Comum'})
        resp = client.get(url)

        assert resp.status_code == 200
        assert list(resp.context['imoveis']) == [cenario['meu']]
        assert list(resp.context['imoveis_mapa']) == [cenario['meu']]
        assert resp.context['total'] == 1

    def test_loteamento_de_outra_imobiliaria_nao_abre(self, client, cenario):
        client.force_login(cenario['usuario'])
        url = reverse('core:loteamento_detalhe', kwargs={'nome': 'Residencial Alheio'})
        resp = client.get(url)

        assert resp.status_code == 302
        assert resp.url == reverse('core:listar_imoveis')
