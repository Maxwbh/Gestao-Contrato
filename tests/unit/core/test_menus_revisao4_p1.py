"""
Quarta revisão de UX dos menus — P1.

- UX19: "Parcelas sem boleto" e "Parcelas com boleto" (Cobrança) usam a lista
  de parcelas com filtro; a seção ativa passa a considerar o filtro, e o
  destaque/grupo aberto é Cobrança (Todas as parcelas continua em Financeiro);
- UX20: com o menu lateral recolhido, um clique no grupo expande o menu e
  deixa o grupo aberto (sem alternar o <details>);
- UX21: ícones mais distintos (Cobrança: código de barras; Cadastros: pasta;
  Comunicação: balões) e, no menu recolhido, nome do módulo com mouse e foco
  do teclado; ponto de pendência no grupo.
"""
import pytest
from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.urls import reverse

from core.navegacao import TELAS, secao_do_menu

User = get_user_model()


@pytest.fixture
def comum(db):
    return User.objects.create_user('revisao4_comum', password='x')


def _html(client, user, url):
    client.force_login(user)
    return client.get(url).content.decode()


def _secao_ativa(html):
    topo = html[html.index('<!-- Navbar -->'):html.index('<!-- Dropdown Structures -->')]
    k = topo.index('class="nav-active"')
    return topo[k:k + 160]


def _grupo_aberto(html):
    sn = html[html.index('id="mobile-sidenav"'):html.index('<!-- Navbar -->')]
    k = sn.index('open class="menu-grupo-atual"')
    return sn[k:sn.index('</summary>', k)]


class TestUX19SecaoComFiltro:
    @pytest.mark.parametrize('query, secao', [
        ('', 'financeiro'),
        ('status_boleto=NAO_GERADO', 'cobranca'),
        ('status_boleto=GERADO', 'cobranca'),
        ('status_boleto=PAGO', 'financeiro'),
    ])
    def test_secao_do_menu(self, query, secao):
        assert secao_do_menu('financeiro', 'listar_parcelas', QueryDict(query)) == secao

    def test_sem_parametros_continua_funcionando(self):
        assert secao_do_menu('financeiro', 'listar_parcelas') == 'financeiro'

    @pytest.mark.django_db
    @pytest.mark.parametrize('query, alvo, grupo', [
        ('', 'dd-financeiro', 'Financeiro'),
        ('?status_boleto=NAO_GERADO', 'dd-cobranca', 'Cobrança'),
        ('?status_boleto=GERADO', 'dd-cobranca', 'Cobrança'),
    ])
    def test_destaque_e_grupo_aberto(self, client, comum, query, alvo, grupo):
        html = _html(client, comum, reverse('financeiro:listar_parcelas') + query)
        assert f'data-target="{alvo}"' in _secao_ativa(html)
        assert f'</i>{grupo}' in _grupo_aberto(html)


@pytest.mark.django_db
class TestUX20RecolhidoAbreOGrupo:
    def test_clique_expande_sem_fechar_o_grupo(self, client, comum):
        html = _html(client, comum, reverse('core:dashboard'))
        assert "e.preventDefault();\n                        raiz.classList.remove('menu-lateral-recolhido');\n" \
               "                        s.parentElement.open = true;" in html


@pytest.mark.django_db
class TestUX21Icones:
    def test_icones_novos_nos_dois_menus(self, client, comum):
        html = _html(client, comum, reverse('core:dashboard'))
        sn = html[html.index('id="mobile-sidenav"'):html.index('<!-- Navbar -->')]
        topo = html[html.index('<!-- Navbar -->'):html.index('<!-- Dropdown Structures -->')]
        for icone, nome in (('fa-barcode', 'Cobrança'), ('fa-folder-open', 'Cadastros'),
                            ('fa-comments', 'Comunicação')):
            assert f'<summary><i class="fas {icone}" aria-hidden="true"></i>{nome}</summary>' in sn
            assert f'<i class="fas {icone}" aria-hidden="true"></i> <span class="nav-rotulo">{nome}</span>' in topo
        for antigo in ('fa-coins', ):
            assert antigo not in topo and antigo not in sn
        # Notificações (dentro de Comunicação) passa a usar o sino
        assert '<i class="fas fa-bell" aria-hidden="true"></i> Notificações' in sn
        assert next(t for t in TELAS if t.chave == 'notificacoes_painel' or t.titulo == 'Notificações').icone == 'fa-bell'

    def test_dica_com_mouse_e_foco(self, client, comum):
        html = _html(client, comum, reverse('core:dashboard'))
        assert "dica.className = 'menu-lateral-dica'" in html
        assert "el.addEventListener('focus', function() { mostrarDica(el); });" in html
        assert "el.addEventListener('mouseenter', function() { mostrarDica(el); });" in html
