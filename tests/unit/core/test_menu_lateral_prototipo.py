"""
P3 da revisão de UX: protótipo do menu lateral.

- é opcional: o padrão continua sendo o menu superior;
- a opção fica no menu da conta e o botão de recolher fica no topo do menu
  lateral;
- a preferência é do usuário (perfil) e vem do servidor como classe no
  <html> (4ª revisão de UX, UX23) — antes ficava no navegador;
- o menu lateral reaproveita o menu do celular (mesmos grupos e itens).
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()


@pytest.fixture
def comum(db):
    return User.objects.create_user('lateral_comum', password='x')


def _html(client, user=None):
    if user:
        client.force_login(user)
    return client.get(reverse('core:dashboard') if user else reverse('accounts:login')).content.decode()


@pytest.mark.django_db
class TestMenuLateralPrototipo:
    def test_padrao_continua_menu_superior(self, client, comum):
        html = _html(client, comum)
        assert '<html lang="pt-BR">' in html  # nenhuma classe vinda do servidor
        assert 'class="dropdown-trigger" href="#!" data-target="dd-cobranca"' in html

    def test_opcao_no_menu_da_conta(self, client, comum):
        html = _html(client, comum)
        dd = html[html.index('id="dd-user"'):]
        dd = dd[:dd.index('</ul>')]
        assert 'id="menu-lateral-toggle"' in dd
        assert 'role="menuitemcheckbox" aria-checked="false"' in dd
        assert 'Menu lateral (protótipo)' in dd

    def test_botao_recolher_no_topo_do_menu(self, client, comum):
        html = _html(client, comum)
        sn = html[html.index('id="mobile-sidenav"'):html.index('<!-- Navbar -->')]
        assert 'class="js-recolher-menu" aria-expanded="true" aria-label="Recolher menu"' in sn
        assert sn.index('js-recolher-menu') < sn.index('menu-inicio')

    def test_preferencia_vem_do_servidor_no_html(self, client, comum):
        from core.models import PerfilUsuario
        html = _html(client, comum)
        assert "localStorage.getItem('menuLateral')" not in html
        PerfilUsuario.objects.filter(usuario=comum).update(menu_lateral=True, menu_lateral_recolhido=True)
        html = _html(client, comum)
        assert '<html lang="pt-BR" class="menu-lateral menu-lateral-recolhido">' in html
        assert 'role="menuitemcheckbox" aria-checked="true"' in html
        client.logout()
        anonimo = _html(client)
        assert 'class="menu-lateral' not in anonimo[:anonimo.index('<head>')]
        assert 'id="menu-lateral-toggle"' not in anonimo
