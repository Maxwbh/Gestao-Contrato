"""
HU-27 — Menu e navegação (revisão de UX, entrega 4).

Aceite: encontrar "Cobrança do mês" pelo menu e pela busca, com o mesmo destino
e as mesmas permissões. Cenário: o destino é o mesmo nas duas larguras (sidenav
do celular e dropdown do computador) e o menu de gestão de usuários acompanha
o perfil da HU-28 (`core.models.pode_gerenciar_usuarios`).

Também: busca por parcela, isolamento por imobiliária (#344) e o bug 50 (link
de contrato na busca dava 404).
"""
import pytest
from django.urls import reverse

from core.models import PerfilUsuario, pode_gerenciar_usuarios
from core.navegacao import (
    GESTOR_USUARIOS, PERMISSAO_TOTAL, TELAS, atalhos_do_usuario, buscar_telas, pode_ver,
)
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImovelFactory, SuperUserFactory, UserFactory,
)


def _usuario_comum():
    user = UserFactory(is_staff=False, is_superuser=False)
    AcessoUsuarioFactory(usuario=user)
    return user


def _admin_local():
    user = _usuario_comum()
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


def _menus(client, user):
    """HTML do menu do celular (sidenav) e do computador (dropdowns)."""
    client.force_login(user)
    html = client.get(reverse('core:dashboard')).content.decode()
    i = html.index('id="mobile-sidenav"')
    sidenav = html[i:html.index('<!-- Navbar -->', i)]
    # computador: barra superior (Início é item direto) + submenus
    j = html.index('<!-- Navbar -->')
    dropdowns = html[j:html.index('<!-- Modal de Erro Global -->', j)]
    return sidenav, dropdowns


def _href(url):
    return f'href="{url}"'


@pytest.mark.django_db
class TestCobrancaDoMesMenuEBusca:

    def test_busca_e_menu_levam_ao_mesmo_destino(self, client):
        user = _usuario_comum()
        sidenav, dropdowns = _menus(client, user)
        resp = client.get(reverse('core:api_busca_global'), {'q': 'cobrança do mês'})
        telas = [r for r in resp.json()['results'] if r['tipo'] == 'tela']
        assert telas and telas[0]['titulo'] == 'Cobrança do mês'
        destino = telas[0]['url']
        assert destino == reverse('financeiro:cobranca_hub')
        assert _href(destino) in sidenav
        assert _href(destino) in dropdowns
        # Mesma permissão: o destino abre para quem o encontrou
        assert client.get(destino).status_code == 200

    def test_busca_sem_acento_tambem_encontra(self, client):
        client.force_login(_usuario_comum())
        resp = client.get(reverse('core:api_busca_global'), {'q': 'cobranca mes'})
        assert any(r.get('chave') == 'cobranca_hub' for r in resp.json()['results'])


@pytest.mark.django_db
class TestParidadeRegistroMenu:
    """Cada tela do registro da busca está no menu das duas larguras, para quem pode vê-la."""

    @pytest.mark.parametrize('perfil', ['comum', 'admin_local', 'superuser'])
    def test_registro_e_menu_batem(self, client, perfil):
        user = {'comum': _usuario_comum, 'admin_local': _admin_local,
                'superuser': SuperUserFactory}[perfil]()
        sidenav, dropdowns = _menus(client, user)
        for tela in TELAS:
            href = _href(tela.url().replace('&', '&amp;'))
            if pode_ver(user, tela):
                assert href in sidenav, f'{tela.chave} falta no menu do celular'
                assert href in dropdowns, f'{tela.chave} falta no menu do computador'
            elif tela.visibilidade in (GESTOR_USUARIOS, PERMISSAO_TOTAL):
                assert href not in sidenav and href not in dropdowns, f'{tela.chave} não devia aparecer'
                assert not [r for r in buscar_telas(user, tela.titulo) if r['chave'] == tela.chave]


@pytest.mark.django_db
class TestGestaoUsuariosSegueHU28:

    @pytest.mark.parametrize('fabrica,esperado', [
        (_usuario_comum, False), (_admin_local, True), (SuperUserFactory, True)])
    def test_menu_de_usuarios_acompanha_o_perfil(self, client, fabrica, esperado):
        user = fabrica()
        assert pode_gerenciar_usuarios(user) is esperado
        sidenav, dropdowns = _menus(client, user)
        for url in (reverse('core:listar_usuarios'), reverse('core:listar_acessos')):
            assert (_href(url) in sidenav) is esperado
            assert (_href(url) in dropdowns) is esperado
        achou = any(r.get('chave') == 'usuarios'
                    for r in client.get(reverse('core:api_busca_global'), {'q': 'usuários'}).json()['results'])
        assert achou is esperado
        if esperado:
            assert client.get(reverse('core:listar_acessos')).status_code == 200

    def test_atalhos_por_perfil(self):
        comum = [a['chave'] for a in atalhos_do_usuario(_usuario_comum())]
        admin = [a['chave'] for a in atalhos_do_usuario(_admin_local())]
        assert 'cobranca_hub' in comum and 'usuarios' not in comum
        assert 'usuarios' in admin and 'configuracoes' not in admin

    def test_atalhos_no_html_da_pagina(self, client):
        client.force_login(_admin_local())
        html = client.get(reverse('core:dashboard')).content.decode()
        assert 'id="busca-atalhos"' in html
        assert 'js-abrir-busca' in html  # botão de busca no celular


@pytest.mark.django_db
class TestBuscaContratoEParcela:

    @pytest.fixture
    def cenario(self, db):
        user = UserFactory(is_staff=False, is_superuser=False)
        imob = AcessoUsuarioFactory(usuario=user).imobiliaria
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob), numero_contrato='HU27-A-001')
        outro = ContratoFactory(numero_contrato='HU27-B-001')
        return user, contrato, outro

    def test_link_de_contrato_abre(self, client, cenario):
        """Bug 50: o link usava o pk e a rota espera o hashid."""
        user, contrato, _ = cenario
        client.force_login(user)
        res = client.get(reverse('core:api_busca_global'), {'q': 'HU27-A'}).json()['results']
        contratos = [r for r in res if r['tipo'] == 'contrato']
        assert len(contratos) == 1
        assert client.get(contratos[0]['url']).status_code == 200

    def test_busca_parcela_por_contrato_e_numero(self, client, cenario):
        user, contrato, _ = cenario
        client.force_login(user)
        res = client.get(reverse('core:api_busca_global'), {'q': 'HU27-A-001/3'}).json()['results']
        parcelas = [r for r in res if r['tipo'] == 'parcela']
        assert len(parcelas) == 1
        assert parcelas[0]['titulo'].startswith('Parcela 3/')
        assert client.get(parcelas[0]['url']).status_code == 200

    def test_busca_nao_traz_outra_imobiliaria(self, client, cenario):
        user, _, outro = cenario
        client.force_login(user)
        for q in ('HU27-B', 'HU27-B-001/3'):
            res = client.get(reverse('core:api_busca_global'), {'q': q}).json()['results']
            assert not [r for r in res if r['tipo'] in ('contrato', 'parcela')], q

    def test_busca_parcela_por_nosso_numero(self, client, cenario):
        user, contrato, outro = cenario
        p = contrato.parcelas.order_by('numero_parcela').first()
        p.nosso_numero = '98765432'
        p.save(update_fields=['nosso_numero'])
        q_outro = outro.parcelas.order_by('numero_parcela').first()
        q_outro.nosso_numero = '98765499'
        q_outro.save(update_fields=['nosso_numero'])
        client.force_login(user)
        res = client.get(reverse('core:api_busca_global'), {'q': '987654'}).json()['results']
        parcelas = [r for r in res if r['tipo'] == 'parcela']
        assert len(parcelas) == 1
        assert contrato.numero_contrato in parcelas[0]['titulo']
