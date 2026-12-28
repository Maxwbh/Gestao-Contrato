"""
P4 da revisão de UX: menu Relatórios.

- os quatro relatórios que já existiam (só "Prestações a pagar" estava no
  menu) e a planilha consolidada ficam no menu Relatórios, nos dois menus;
- "Prestações a pagar" sai de Financeiro (sem item duplicado);
- as telas de relatório destacam Relatórios (computador) e abrem o grupo no
  celular; a busca (HU-27) encontra os quatro;
- a planilha é download: não entra nos recentes.
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.navegacao import TELAS, buscar_telas, secao_do_menu

User = get_user_model()

RELATORIOS = ('relatorio_prestacoes_a_pagar', 'relatorio_prestacoes_pagas',
              'relatorio_posicao_contratos', 'relatorio_previsao_reajustes')


@pytest.fixture
def comum(db):
    return User.objects.create_user('relatorios_comum', password='x')


def _paginas(client, user, url=None):
    client.force_login(user)
    html = client.get(url or reverse('core:dashboard')).content.decode()
    i = html.index('id="mobile-sidenav"')
    sidenav = html[i:html.index('<!-- Navbar -->', i)]
    topo = html[html.index('<!-- Navbar -->'):html.index('<!-- Dropdown Structures -->')]
    j = html.index('id="dd-relatorios"')
    dd = html[j:html.index('</ul>', j)]
    k = html.index('id="dd-financeiro"')
    dd_fin = html[k:html.index('</ul>', k)]
    return html, sidenav, topo, dd, dd_fin


def _grupo_celular(sidenav, nome):
    i = sidenav.index(f'</i>{nome}</summary>')
    return sidenav[i:sidenav.index('</details>', i)]


@pytest.mark.django_db
class TestMenuRelatorios:
    def test_quatro_relatorios_e_planilha_nos_dois_menus(self, client, comum):
        _, sidenav, topo, dd, _ = _paginas(client, comum)
        assert 'data-target="dd-relatorios"' in topo
        cel = _grupo_celular(sidenav, 'Relatórios')
        for nome in RELATORIOS:
            url = reverse(f'financeiro:{nome}')
            assert f'href="{url}"' in dd, nome
            assert f'href="{url}"' in cel, nome
        planilha = reverse('financeiro:exportar_relatorio_consolidado') + '?formato=xlsx'
        assert f'href="{planilha}" download' in dd
        assert f'href="{planilha}" download' in cel
        for grupo in ('>Recebimentos<', '>Contratos<', '>Exportação<'):
            assert grupo in dd and grupo in cel

    def test_relatorios_depois_de_comunicacao(self, client, comum):
        _, sidenav, topo, _, _ = _paginas(client, comum)
        assert topo.index('data-target="dd-notificacoes"') < topo.index('data-target="dd-relatorios"')
        assert sidenav.index('</i>Comunicação</summary>') < sidenav.index('</i>Relatórios</summary>')

    def test_prestacoes_a_pagar_sai_de_financeiro(self, client, comum):
        _, sidenav, _, _, dd_fin = _paginas(client, comum)
        url = reverse('financeiro:relatorio_prestacoes_a_pagar')
        assert url not in dd_fin
        assert url not in _grupo_celular(sidenav, 'Financeiro')
        assert reverse('financeiro:dashboard_conciliacao') in dd_fin
        assert '>Conciliação<' in dd_fin

    @pytest.mark.parametrize('nome', RELATORIOS)
    def test_tela_de_relatorio_destaca_relatorios(self, client, comum, nome):
        assert secao_do_menu('financeiro', nome) == 'relatorios'
        _, sidenav, topo, _, _ = _paginas(client, comum, reverse(f'financeiro:{nome}'))
        k = topo.index('data-target="dd-relatorios"')
        assert 'class="nav-active"' in topo[k - 80:k]
        i = sidenav.index('</i>Relatórios</summary>')
        assert 'open class="menu-grupo-atual"' in sidenav[i - 140:i]

    def test_busca_encontra_os_relatorios(self, comum):
        chaves = {t.chave for t in TELAS if t.grupo == 'Relatórios'}
        assert chaves == {'relatorios', 'relatorio_pagas', 'relatorio_posicao', 'relatorio_reajustes'}
        achados = {r['chave'] for r in buscar_telas(comum, 'relatorios')}
        assert chaves <= achados
        assert {r['chave'] for r in buscar_telas(comum, 'prestações pagas')} >= {'relatorio_pagas'}

    def test_planilha_nao_entra_nos_recentes(self, client, comum):
        html, *_ = _paginas(client, comum)
        assert ("'#mobile-sidenav a[href^=\"/\"]:not([download]), "
                ".app-dropdown a[href^=\"/\"]:not([download])'") in html

    def test_conta_com_nome_na_dica(self, client, comum):
        _, _, topo, _, _ = _paginas(client, comum)
        assert 'data-target="dd-user" aria-label="Minha conta" title="Minha conta: relatorios_comum"' in topo
