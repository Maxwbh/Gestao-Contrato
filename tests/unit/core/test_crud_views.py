"""
Section 7.2 P2 — Unit tests for core CRUD views.

Tests: Imobiliaria, Imovel, Comprador list/create/update/delete views.
Authenticated users get 200; unauthenticated users are redirected.
"""

import pytest
from django.test import Client
from django.urls import reverse

from tests.fixtures.factories import (
    UserFactory,
    ImobiliariaFactory,
    ImovelFactory,
    CompradorFactory,
    ContabilidadeFactory,
    AcessoUsuarioFactory,
)

pytestmark = pytest.mark.django_db


def make_client(user=None):
    """Return a test client, optionally authenticated."""
    c = Client(enforce_csrf_checks=False)
    if user:
        c.force_login(user)
    return c


def sget(client, url):
    """GET over HTTPS to bypass SECURE_SSL_REDIRECT=True."""
    return client.get(url, secure=True)


def anon_get(url):
    """Anonymous GET over HTTPS, returns redirect status code."""
    return Client().get(url, secure=True)


# =============================================================================
# IMOBILIARIA CRUD
# =============================================================================

class TestImobiliariaListView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:listar_imobiliarias'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:listar_imobiliarias'))
        assert response.status_code == 200

    def test_shows_imobiliarias(self):
        user = UserFactory.create()
        ImobiliariaFactory.create()
        response = sget(make_client(user), reverse('core:listar_imobiliarias'))
        assert response.status_code == 200


class TestImobiliariaCreateView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:criar_imobiliaria'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:criar_imobiliaria'))
        assert response.status_code == 200


class TestImobiliariaUpdateView:
    def test_unauthenticated_redirects(self):
        imob = ImobiliariaFactory.create()
        response = anon_get(reverse('core:editar_imobiliaria', args=[imob.pk]))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        imob = ImobiliariaFactory.create()
        AcessoUsuarioFactory(usuario=user, contabilidade=imob.contabilidade, imobiliaria=imob)
        response = sget(make_client(user), reverse('core:editar_imobiliaria', args=[imob.pk]))
        assert response.status_code == 200

    def test_404_for_nonexistent(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:editar_imobiliaria', args=[99999]))
        assert response.status_code == 404


class TestImobiliariaDeleteView:
    def test_unauthenticated_redirects(self):
        imob = ImobiliariaFactory.create()
        response = anon_get(reverse('core:excluir_imobiliaria', args=[imob.pk]))
        assert response.status_code == 302

    def test_post_authenticated_redirects(self):
        user = UserFactory.create()
        imob = ImobiliariaFactory.create()
        AcessoUsuarioFactory(usuario=user, contabilidade=imob.contabilidade, imobiliaria=imob,
                             pode_excluir=True)
        client = make_client(user)
        response = client.post(reverse('core:excluir_imobiliaria', args=[imob.pk]))
        assert response.status_code == 302

    def test_post_sem_pode_excluir_403(self):
        user = UserFactory.create()
        imob = ImobiliariaFactory.create()
        AcessoUsuarioFactory(usuario=user, contabilidade=imob.contabilidade, imobiliaria=imob,
                             pode_excluir=False)
        response = make_client(user).post(reverse('core:excluir_imobiliaria', args=[imob.pk]))
        assert response.status_code == 403
        imob.refresh_from_db()
        assert imob.ativo is True


# =============================================================================
# IMOVEL CRUD
# =============================================================================

class TestImovelListView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:listar_imoveis'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:listar_imoveis'))
        assert response.status_code == 200


class TestImovelCreateView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:criar_imovel'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        # Grupo C: cadastrar exige pode_editar em alguma imobiliária.
        user = AcessoUsuarioFactory(pode_editar=True).usuario
        response = sget(make_client(user), reverse('core:criar_imovel'))
        assert response.status_code == 200

    def test_sem_imobiliaria_editavel_redireciona(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:criar_imovel'))
        assert response.status_code == 302


class TestImovelUpdateView:
    def test_unauthenticated_redirects(self):
        imovel = ImovelFactory.create()
        response = anon_get(reverse('core:editar_imovel', args=[imovel.pk]))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        imovel = ImovelFactory.create()
        AcessoUsuarioFactory(usuario=user, contabilidade=imovel.imobiliaria.contabilidade,
                             imobiliaria=imovel.imobiliaria)
        response = sget(make_client(user), reverse('core:editar_imovel', args=[imovel.pk]))
        assert response.status_code == 200


class TestImovelDeleteView:
    def test_unauthenticated_redirects(self):
        imovel = ImovelFactory.create()
        response = anon_get(reverse('core:excluir_imovel', args=[imovel.pk]))
        assert response.status_code == 302

    def test_post_authenticated_soft_deletes(self):
        user = UserFactory.create()
        imovel = ImovelFactory.create()
        # Grupo C: desativar exige pode_excluir.
        AcessoUsuarioFactory(usuario=user, contabilidade=imovel.imobiliaria.contabilidade,
                             imobiliaria=imovel.imobiliaria, pode_excluir=True)
        client = make_client(user)
        response = client.post(reverse('core:excluir_imovel', args=[imovel.pk]))
        assert response.status_code == 302
        imovel.refresh_from_db()
        assert imovel.ativo is False


# =============================================================================
# COMPRADOR CRUD
# =============================================================================

class TestCompradorListView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:listar_compradores'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        user = UserFactory.create()
        response = sget(make_client(user), reverse('core:listar_compradores'))
        assert response.status_code == 200


class TestCompradorCreateView:
    def test_unauthenticated_redirects(self):
        response = anon_get(reverse('core:criar_comprador'))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        # Grupo C: cadastrar exige pode_editar em alguma imobiliária.
        user = AcessoUsuarioFactory(pode_editar=True).usuario
        response = sget(make_client(user), reverse('core:criar_comprador'))
        assert response.status_code == 200


class TestCompradorUpdateView:
    def test_unauthenticated_redirects(self):
        comprador = CompradorFactory.create()
        response = anon_get(reverse('core:editar_comprador', args=[comprador.pk]))
        assert response.status_code == 302

    def test_authenticated_returns_200(self):
        # D17: usuário comum só edita comprador vinculado a imobiliária sua.
        acesso = AcessoUsuarioFactory.create()
        user = acesso.usuario
        comprador = CompradorFactory.create()
        comprador.imobiliarias.add(acesso.imobiliaria)
        response = sget(make_client(user), reverse('core:editar_comprador', args=[comprador.pk]))
        assert response.status_code == 200


class TestCompradorDeleteView:
    def test_unauthenticated_redirects(self):
        comprador = CompradorFactory.create()
        response = anon_get(reverse('core:excluir_comprador', args=[comprador.pk]))
        assert response.status_code == 302

    def test_post_authenticated_soft_deletes(self):
        acesso = AcessoUsuarioFactory.create(pode_excluir=True)  # grupo C: desativar exige pode_excluir
        user = acesso.usuario
        comprador = CompradorFactory.create()
        comprador.imobiliarias.add(acesso.imobiliaria)
        client = make_client(user)
        response = client.post(reverse('core:excluir_comprador', args=[comprador.pk]))
        assert response.status_code == 302
        comprador.refresh_from_db()
        assert comprador.ativo is False


# =============================================================================
# CONTABILIDADE CRUD
# =============================================================================

class TestContabilidadeDeleteView:
    def test_unauthenticated_redirects(self):
        contabilidade = ContabilidadeFactory.create()
        response = anon_get(reverse('core:excluir_contabilidade', args=[contabilidade.pk]))
        assert response.status_code == 302

    def test_post_authenticated_soft_deletes(self):
        # Excluir contabilidade é administração global (superusuário — D30).
        user = UserFactory.create(is_superuser=True)
        contabilidade = ContabilidadeFactory.create()
        client = make_client(user)
        response = client.post(reverse('core:excluir_contabilidade', args=[contabilidade.pk]))
        assert response.status_code == 302
        contabilidade.refresh_from_db()
        assert contabilidade.ativo is False

    def test_post_usuario_comum_403(self):
        acesso = AcessoUsuarioFactory.create(pode_excluir=True)
        client = make_client(acesso.usuario)
        response = client.post(reverse('core:excluir_contabilidade', args=[acesso.contabilidade.pk]))
        assert response.status_code == 403
        acesso.contabilidade.refresh_from_db()
        assert acesso.contabilidade.ativo is True


# =============================================================================
# ACESSO USUARIO CRUD
# =============================================================================

class TestAcessoUsuarioDeleteView:
    def test_unauthenticated_redirects(self):
        acesso = AcessoUsuarioFactory.create()
        response = anon_get(reverse('core:excluir_acesso', args=[acesso.pk]))
        assert response.status_code == 302

    def test_post_authenticated_soft_deletes(self):
        # HU-28: gerir acessos passou a exigir administrador.
        user = UserFactory.create(is_staff=True, is_superuser=True)
        acesso = AcessoUsuarioFactory.create()
        client = make_client(user)
        response = client.post(reverse('core:excluir_acesso', args=[acesso.pk]))
        assert response.status_code == 302
        acesso.refresh_from_db()
        assert acesso.ativo is False
