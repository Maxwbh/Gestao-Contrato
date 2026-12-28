"""
Quarta revisão de UX dos menus — P2.

- UX22: item da página atual marcado no submenu (aria-current + destaque);
- UX23: preferência do menu lateral por usuário (perfil), não por navegador;
- favoritos por usuário no servidor (continuam ao sair; os recentes, não);
- UX24: menu lateral em "Aparência" no menu da conta;
- UX25: favoritar direto pelo submenu e grupo Favoritos no menu do celular.
"""
import json

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import FavoritoNavegacao, PerfilUsuario
from core.views_navegacao import endereco_interno

User = get_user_model()


@pytest.fixture
def ana(db):
    return User.objects.create_user('ana_nav', password='x')


@pytest.fixture
def bia(db):
    return User.objects.create_user('bia_nav', password='x')


def _alternar(client, url, titulo='Tela', tipo='tela'):
    return client.post(reverse('core:api_favoritos_alternar'), {'url': url, 'titulo': titulo, 'tipo': tipo})


class TestEnderecoInterno:
    @pytest.mark.parametrize('url', ['/contratos/', '/financeiro/parcelas/?status_boleto=GERADO'])
    def test_aceita_caminho_interno(self, url):
        assert endereco_interno(url) == url

    @pytest.mark.parametrize('url', [
        'https://exemplo.com/', '//exemplo.com/x', 'javascript:alert(1)', 'contratos/',
        '/\\exemplo.com', '/a\nb', '', None, '/' + 'a' * 600,
    ])
    def test_recusa_externo_ou_invalido(self, url):
        assert endereco_interno(url) is None


@pytest.mark.django_db
class TestFavoritosNoServidor:
    def test_exige_login_e_post(self, client, ana):
        r = _alternar(client, '/contratos/')
        assert r.status_code == 302
        client.force_login(ana)
        assert client.get(reverse('core:api_favoritos_alternar')).status_code == 405

    def test_alternar_adiciona_e_remove(self, client, ana):
        client.force_login(ana)
        r = _alternar(client, '/contratos/', 'Todos os contratos')
        assert r.status_code == 200 and r.json()['favorito'] is True
        assert r.json()['favoritos'] == [{'url': '/contratos/', 'titulo': 'Todos os contratos', 'tipo': 'tela'}]
        r = _alternar(client, '/contratos/', 'Todos os contratos')
        assert r.json()['favorito'] is False and r.json()['favoritos'] == []

    def test_mais_recente_primeiro_e_limite(self, client, ana):
        client.force_login(ana)
        for i in range(FavoritoNavegacao.LIMITE + 2):
            _alternar(client, f'/tela/{i}/', f'Tela {i}')
        favs = client.get(reverse('core:api_favoritos')).json()['favoritos']
        assert len(favs) == FavoritoNavegacao.LIMITE
        assert favs[0]['url'] == f'/tela/{FavoritoNavegacao.LIMITE + 1}/'
        assert '/tela/0/' not in [f['url'] for f in favs]

    @pytest.mark.parametrize('dados', [
        {'url': 'https://exemplo.com/', 'titulo': 'X', 'tipo': 'tela'},
        {'url': '/contratos/', 'titulo': '', 'tipo': 'tela'},
        {'url': '/contratos/', 'titulo': 'X', 'tipo': 'comprador'},
    ])
    def test_recusa_dado_invalido(self, client, ana, dados):
        client.force_login(ana)
        r = client.post(reverse('core:api_favoritos_alternar'), dados)
        assert r.status_code == 400
        assert not FavoritoNavegacao.objects.exists()

    def test_cada_usuario_ve_os_seus(self, client, ana, bia):
        client.force_login(ana)
        _alternar(client, '/contratos/', 'Contratos')
        client.force_login(bia)
        assert client.get(reverse('core:api_favoritos')).json()['favoritos'] == []

    def test_importa_favoritos_do_navegador_uma_vez(self, client, ana):
        client.force_login(ana)
        itens = [{'url': '/a/', 'titulo': 'A', 'tipo': 'tela'}, {'url': '/b/', 'titulo': 'B', 'tipo': 'contrato'},
                 {'url': 'https://fora/', 'titulo': 'Fora', 'tipo': 'tela'}]
        r = client.post(reverse('core:api_favoritos_importar'), {'itens': json.dumps(itens)})
        assert r.json()['importados'] == 2
        assert [f['url'] for f in r.json()['favoritos']] == ['/a/', '/b/']  # mesma ordem do navegador
        r = client.post(reverse('core:api_favoritos_importar'), {'itens': json.dumps(itens)})
        assert r.json()['importados'] == 0

    def test_continuam_depois_de_sair(self, client, ana):
        client.force_login(ana)
        _alternar(client, '/contratos/', 'Contratos')
        client.post(reverse('accounts:logout'))
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert '"url": "/contratos/"' in html  # json_script "nav-favoritos"


@pytest.mark.django_db
class TestFavoritosNoMenu:
    def test_grupo_favoritos_oculto_sem_favoritos(self, client, ana):
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert '<li class="menu-favoritos" hidden>' in html

    def test_grupo_favoritos_lista_e_escapa_o_titulo(self, client, ana):
        FavoritoNavegacao.objects.create(usuario=ana, url='/contratos/', titulo='<b>Contratos</b>')
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        sn = html[html.index('id="mobile-sidenav"'):html.index('<!-- Navbar -->')]
        grupo = sn[sn.index('class="menu-favoritos"'):]
        grupo = grupo[:grupo.index('</details>')]
        assert 'hidden' not in grupo[:40]
        assert '<a href="/contratos/" data-fav-tipo="tela">' in grupo
        assert '&lt;b&gt;Contratos&lt;/b&gt;' in grupo and '<b>Contratos</b>' not in grupo
        # o grupo vem logo depois de Início
        assert sn.index('menu-inicio') < sn.index('class="menu-favoritos"') < sn.index('</i>Cobrança</summary>')

    def test_script_do_menu_carregado(self, client, ana):
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert 'js/menu-navegacao.js' in html
        assert html.index('js/menu-navegacao.js') < html.index('var K_FAV_ANTIGO')


@pytest.mark.django_db
class TestPreferenciaPorUsuario:
    def test_salva_no_perfil(self, client, ana):
        client.force_login(ana)
        r = client.post(reverse('core:api_preferencias_menu'), {'menu_lateral': '1', 'menu_lateral_recolhido': '1'})
        assert r.json() == {'menu_lateral': True, 'menu_lateral_recolhido': True}
        perfil = PerfilUsuario.objects.get(usuario=ana)
        assert perfil.menu_lateral and perfil.menu_lateral_recolhido

    def test_cada_usuario_tem_a_sua(self, client, ana, bia):
        PerfilUsuario.objects.filter(usuario=ana).update(menu_lateral=True)
        PerfilUsuario.objects.filter(usuario=bia).update(menu_lateral=False)
        client.force_login(bia)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert '<html lang="pt-BR">' in html
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert '<html lang="pt-BR" class="menu-lateral">' in html

    def test_recolhido_so_vale_com_menu_lateral(self, client, ana):
        PerfilUsuario.objects.filter(usuario=ana).update(menu_lateral=False, menu_lateral_recolhido=True)
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        assert '<html lang="pt-BR">' in html

    def test_exige_login_e_post(self, client, ana):
        assert client.post(reverse('core:api_preferencias_menu'), {'menu_lateral': '1'}).status_code == 302
        client.force_login(ana)
        assert client.get(reverse('core:api_preferencias_menu')).status_code == 405

    def test_aparencia_no_menu_da_conta(self, client, ana):
        client.force_login(ana)
        html = client.get(reverse('core:dashboard')).content.decode()
        dd = html[html.index('id="dd-user"'):]
        dd = dd[:dd.index('</ul>')]
        assert dd.index('>Aparência<') < dd.index('id="dark-mode-toggle"') < dd.index('id="menu-lateral-toggle"')
