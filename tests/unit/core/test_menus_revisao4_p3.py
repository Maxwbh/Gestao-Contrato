"""
Quarta revisão de UX dos menus — P3.

- UX26: Administração em duas colunas com título — "Gestão e segurança"
  (Usuários e acessos, Auditoria, Configurações) | "Configuração técnica"
  (Integrações, Inteligência artificial, Manutenção);
- menu lateral: a rolagem do menu continua a mesma ao trocar de página;
- validação do menu lateral nas telas do roteiro: a conciliação bancária
  não passa da largura do celular.
"""
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()
RAIZ = Path(__file__).resolve().parents[3]


def _dd_admin(html):
    ini = html.index('<ul id="dd-admin"')
    return html[ini:html.index('</ul>', ini)]


@pytest.mark.django_db
class TestAdministracaoEmDuasColunas:
    def test_colunas_e_ordem_dos_grupos(self, client):
        su = User.objects.create_superuser('su_p3', password='x')
        client.force_login(su)
        adm = _dd_admin(client.get(reverse('core:dashboard')).content.decode())
        ordem = ['>Gestão e segurança<', '>Usuários e acessos<', '>Auditoria<', '>Configurações<',
                 '>Configuração técnica<', '>Integrações<', '>Inteligência artificial<', '>Manutenção<']
        pos = [adm.index(x) for x in ordem]
        assert pos == sorted(pos)

    def test_staff_sem_superusuario_sem_colunas(self, client):
        staff = User.objects.create_user('staff_p3', password='x', is_staff=True)
        client.force_login(staff)
        adm = _dd_admin(client.get(reverse('core:dashboard')).content.decode())
        assert 'menu-coluna-titulo' not in adm
        assert '>Manutenção<' in adm


def test_css_dos_titulos_de_coluna():
    css = (RAIZ / 'static/css/custom.css').read_text()
    assert '.app-dropdown-colunas > li.menu-coluna-titulo {' in css
    assert '#dd-admin > li.menu-coluna-titulo { display: none; }' in css


def test_menu_lateral_preserva_a_rolagem():
    js = (RAIZ / 'static/js/menu-navegacao.js').read_text()
    assert "var CHAVE_ROLAGEM = 'gc_menu_lateral_rolagem';" in js
    assert "raiz.addEventListener('pagehide', guardarRolagem);" in js
    assert 'sessionStorage.setItem(CHAVE_ROLAGEM' in js  # só nesta aba, nada vai ao servidor
    assert "atual.scrollIntoView({block: 'center'})" in js


def test_conciliacao_cabe_no_celular():
    html = (RAIZ / 'templates/financeiro/conciliacao/dashboard.html').read_text()
    assert '<div class="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-4">' in html
    assert '<div class="col-lg-7" style="min-width:0">' in html
