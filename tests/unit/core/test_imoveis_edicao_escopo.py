"""
HU-22 — Edição, desativação e polígono de imóvel respeitam o escopo de
imobiliárias do usuário (isolamento multi-tenant).
"""
from decimal import Decimal

import pytest
from django.urls import reverse

from core.models import Imovel, VerticePoligono
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ImobiliariaFactory, ImovelFactory, SuperUserFactory,
)


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory()
    imob_outra = ImobiliariaFactory()
    meu = ImovelFactory(imobiliaria=acesso.imobiliaria, identificacao='Meu Lote')
    alheio = ImovelFactory(imobiliaria=imob_outra, identificacao='Lote Alheio')
    VerticePoligono.objects.create(
        imovel=alheio, ordem=0, latitude=Decimal('-19.47'), longitude=Decimal('-44.25'))
    return {
        'usuario': acesso.usuario, 'imob_minha': acesso.imobiliaria,
        'imob_outra': imob_outra, 'meu': meu, 'alheio': alheio,
    }


@pytest.mark.django_db
class TestEdicaoImovelEscopo:
    def test_editar_imovel_de_outra_imobiliaria_da_404(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:editar_imovel', args=[cenario['alheio'].pk]))
        assert resp.status_code == 404

    def test_post_edicao_de_outra_imobiliaria_nao_altera(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.post(reverse('core:editar_imovel', args=[cenario['alheio'].pk]),
                           {'identificacao': 'Invadido'})
        assert resp.status_code == 404
        cenario['alheio'].refresh_from_db()
        assert cenario['alheio'].identificacao == 'Lote Alheio'

    def test_editar_imovel_proprio_abre(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:editar_imovel', args=[cenario['meu'].pk]))
        assert resp.status_code == 200
        opcoes = list(resp.context['form'].fields['imobiliaria'].queryset)
        assert opcoes == [cenario['imob_minha']]

    def test_form_imovel_recusa_imobiliaria_fora_do_escopo(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.post(reverse('core:criar_imovel'), {
            'imobiliaria': cenario['imob_outra'].pk, 'tipo': 'LOTE',
            'identificacao': 'Lote Novo',
        })
        assert resp.status_code == 200
        assert 'imobiliaria' in resp.context['form'].errors
        assert not Imovel.objects.filter(identificacao='Lote Novo').exists()

    def test_superuser_edita_qualquer_imovel(self, client, cenario):
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('core:editar_imovel', args=[cenario['alheio'].pk]))
        assert resp.status_code == 200


@pytest.mark.django_db
class TestDesativacaoImovelEscopo:
    def test_desativar_imovel_de_outra_imobiliaria_da_404(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.post(reverse('core:excluir_imovel', args=[cenario['alheio'].pk]))
        assert resp.status_code == 404
        cenario['alheio'].refresh_from_db()
        assert cenario['alheio'].ativo is True

    def test_desativar_imovel_proprio(self, client, cenario):
        # Grupo C: desativar exige pode_excluir.
        from core.models import AcessoUsuario
        AcessoUsuario.objects.filter(usuario=cenario['usuario']).update(pode_excluir=True)
        client.force_login(cenario['usuario'])
        resp = client.post(reverse('core:excluir_imovel', args=[cenario['meu'].pk]))
        assert resp.status_code == 302
        cenario['meu'].refresh_from_db()
        assert cenario['meu'].ativo is False


@pytest.mark.django_db
class TestPoligonoImovelEscopo:
    def test_ler_poligono_de_outra_imobiliaria_da_404(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:api_poligono_imovel', args=[cenario['alheio'].pk]))
        assert resp.status_code == 404

    def test_ler_poligono_proprio(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:api_poligono_imovel', args=[cenario['meu'].pk]))
        assert resp.status_code == 200
        assert resp.json()['vertices'] == []

    def test_superuser_le_poligono_de_qualquer_imobiliaria(self, client, cenario):
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('core:api_poligono_imovel', args=[cenario['alheio'].pk]))
        assert resp.status_code == 200
        assert len(resp.json()['vertices']) == 1
