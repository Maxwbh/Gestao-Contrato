"""
Revisão de UX dos menus (horizontal ajustado).

Cenários:
- Administração é um menu próprio, com grupos (Usuários e segurança,
  Configurações gerais, Inteligência artificial, Manutenção) e cada grupo só
  aparece para quem pode usá-lo;
- Templates, Servidores de e-mail e WhatsApp saem de Comunicação e entram em
  Administração › Configurações gerais, que segue visível a todos (essas telas
  só exigem login — o acesso não muda);
- Régua de Cobrança fica só em Cobrança; Boletos Pendentes/Gerados vão para
  Cobrança; Reajustes para Contratos;
- o menu da conta tem nome, perfil, Meu perfil, Alterar senha, Modo escuro e
  Sair — Sair é um formulário POST com CSRF, no topo e no rodapé do celular;
- a seção da tela atual é a mesma no destaque do computador e no grupo que
  abre sozinho no celular.
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.navegacao import secao_do_menu

User = get_user_model()


def _menus(client, user, url=None):
    client.force_login(user)
    html = client.get(url or reverse('financeiro:listar_parcelas')).content.decode()
    i = html.index('id="mobile-sidenav"')
    sidenav = html[i:html.index('<!-- Navbar -->', i)]
    j = html.index('<!-- Dropdown Structures -->')
    dropdowns = html[j:html.index('<!-- Modal de Erro Global -->', j)]
    topo = html[html.index('<!-- Navbar -->'):j]
    return sidenav, topo, dropdowns


def _bloco(dropdowns, dd_id):
    i = dropdowns.index(f'id="{dd_id}"')
    return dropdowns[i:dropdowns.index('</ul>', i)]


def _grupo_celular(sidenav, nome):
    i = sidenav.index(f'</i>{nome}</summary>')
    return sidenav[i:sidenav.index('</details>', i)]


@pytest.fixture
def comum(db):
    return User.objects.create_user('equipe', password='x')


@pytest.fixture
def superusuario(db):
    return User.objects.create_superuser('raiz', password='x', email='raiz@example.com')


@pytest.mark.django_db
class TestOrganizacao:
    def test_regua_so_em_cobranca(self, client, comum):
        sidenav, _, dd = _menus(client, comum)
        regua = reverse('notificacoes:listar_regras')
        assert regua in _bloco(dd, 'dd-cobranca')
        assert regua not in _bloco(dd, 'dd-notificacoes')
        assert regua in _grupo_celular(sidenav, 'Cobrança')
        assert regua not in _grupo_celular(sidenav, 'Comunicação')
        assert dd.count(f'href="{regua}"') == 1

    def test_boletos_em_cobranca_e_reajustes_em_contratos(self, client, comum):
        _, _, dd = _menus(client, comum)
        cob, fin, con = _bloco(dd, 'dd-cobranca'), _bloco(dd, 'dd-financeiro'), _bloco(dd, 'dd-contratos')
        assert 'status_boleto=NAO_GERADO' in cob and 'status_boleto=NAO_GERADO' not in fin
        assert 'status_boleto=GERADO"' in cob and 'status_boleto=GERADO"' not in fin
        assert reverse('financeiro:reajustes_pendentes') in con
        assert reverse('financeiro:reajustes_pendentes') not in fin

    def test_modelos_em_comunicacao_e_administracao_some_para_usuario_comum(self, client, comum):
        """UX13: Modelos de mensagens em Comunicação; sem nada para administrar, não há Administração."""
        sidenav, topo, dd = _menus(client, comum)
        com = _bloco(dd, 'dd-notificacoes')
        modelos = reverse('notificacoes:listar_templates')
        assert modelos in com and 'Modelos de mensagens' in com
        assert modelos in _grupo_celular(sidenav, 'Comunicação')
        assert 'data-target="dd-admin"' not in topo
        assert 'id="dd-admin"' not in dd
        assert '</i>Administração</summary>' not in sidenav
        for nome in ('listar_config_email', 'listar_config_whatsapp'):
            assert reverse(f'notificacoes:{nome}') not in topo + dd + sidenav

    def test_integracoes_so_para_superusuario(self, client, superusuario):
        sidenav, _, dd = _menus(client, superusuario)
        adm = _bloco(dd, 'dd-admin')
        for nome in ('listar_config_email', 'listar_config_whatsapp'):
            assert reverse(f'notificacoes:{nome}') in adm
            assert reverse(f'notificacoes:{nome}') in _grupo_celular(sidenav, 'Administração')
        assert reverse('notificacoes:listar_templates') not in adm

    def test_superusuario_ve_os_seis_grupos_com_manutencao_por_ultimo(self, client, superusuario):
        sidenav, _, dd = _menus(client, superusuario)
        adm = _bloco(dd, 'dd-admin')
        # UX26 (4ª revisão): Gestão e segurança | Configuração técnica
        grupos = ('>Usuários e acessos<', '>Auditoria<', '>Configurações<', '>Integrações<',
                  '>Inteligência artificial<', '>Manutenção<')
        posicoes = [adm.index(g) for g in grupos]
        assert posicoes == sorted(posicoes)
        integ = adm[adm.index('>Integrações<'):adm.index('>Inteligência artificial<')]
        assert reverse('notificacoes:listar_config_email') in integ
        assert reverse('notificacoes:listar_config_whatsapp') in integ
        audit = adm[adm.index('>Auditoria<'):adm.index('>Configurações<')]
        assert reverse('core:auditoria_log') in audit
        assert 'menu-manutencao' in adm
        assert adm.index(reverse('core:pagina_dados_teste')) > adm.index('>Manutenção<')
        assert adm.index('/admin/') > adm.index('>Manutenção<')
        # computador: duas colunas com título; a segunda começa em Integrações
        assert 'app-dropdown-colunas' in dd[dd.index('id="dd-admin"') - 10:dd.index('id="dd-admin"') + 120]
        assert adm.index('<li class="menu-coluna-titulo">Gestão e segurança</li>') < adm.index('>Usuários e acessos<')
        nova = '<li class="menu-coluna-nova menu-coluna-titulo">Configuração técnica</li>'
        assert adm.index('>Configurações<') < adm.index(nova) < adm.index('>Integrações<')
        assert adm.count('menu-coluna-nova') == 1
        # celular: sem títulos de coluna
        assert 'menu-coluna-titulo' not in _grupo_celular(sidenav, 'Administração')
        # celular: mesmos grupos, na mesma ordem
        cel = _grupo_celular(sidenav, 'Administração')
        assert [cel.index(g) for g in grupos] == sorted(cel.index(g) for g in grupos)

    def test_admin_local_ve_so_usuarios_e_acessos(self, client):
        from core.models import PerfilUsuario
        admin = User.objects.create_user('admin_local_menu', password='x')
        PerfilUsuario.objects.update_or_create(usuario=admin, defaults={'papel': PerfilUsuario.PAPEL_ADMIN})
        _, topo, dd = _menus(client, admin)
        adm = _bloco(dd, 'dd-admin')
        assert '>Usuários e acessos<' in adm
        for g in ('>Configurações<', '>Integrações<', '>Inteligência artificial<', '>Auditoria<', '>Manutenção<'):
            assert g not in adm
        assert 'menu-coluna-titulo' not in adm
        assert 'app-dropdown-colunas' not in dd

    def test_cadastros_sem_subtitulos(self, client, comum):
        _, _, dd = _menus(client, comum)
        cad = _bloco(dd, 'dd-cadastros')
        assert 'dropdown-header-item' not in cad
        assert 'Compradores' in cad and 'Imóveis' in cad

    def test_inicio_na_barra_e_no_celular(self, client, comum):
        sidenav, topo, _ = _menus(client, comum)
        painel = reverse('core:dashboard')
        assert f'<a href="{painel}" class="nav-inicio" aria-label="Início"' in topo
        assert f'<a href="{painel}" class="menu-inicio">' in sidenav
        # no painel, o Início fica destacado nos dois menus
        sidenav, topo, _ = _menus(client, comum, painel)
        k = topo.index('class="nav-active"')
        assert 'class="nav-inicio"' in topo[k:k + 200] and 'aria-current="page"' in topo[k:k + 300]
        assert 'class="menu-inicio-atual"' in sidenav
        assert 'open class="menu-grupo-atual"' not in sidenav


@pytest.mark.django_db
class TestConta:
    def test_sair_e_post_com_csrf_no_topo_conta_e_celular(self, client, comum):
        sidenav, topo, dd = _menus(client, comum)
        logout = reverse('accounts:logout')
        for trecho in (topo, _bloco(dd, 'dd-user'), sidenav):
            assert f'<form method="post" action="{logout}" class="form-sair">' in trecho
            assert 'csrfmiddlewaretoken' in trecho
        assert f'<a href="{logout}"' not in topo + dd + sidenav
        assert 'menu-sair-rodape' in sidenav

    def test_menu_da_conta_mostra_nome_e_perfil(self, client, comum, superusuario):
        _, _, dd = _menus(client, comum)
        conta = _bloco(dd, 'dd-user')
        assert 'equipe' in conta and 'Equipe' in conta
        for item in ('Meu perfil', 'Alterar senha', 'Modo escuro', 'Sair'):
            assert item in conta
        client.logout()
        _, _, dd = _menus(client, superusuario)
        assert 'Administrador do sistema' in _bloco(dd, 'dd-user')

    def test_sair_por_post_encerra_a_sessao(self, client, comum):
        client.force_login(comum)
        resposta = client.post(reverse('accounts:logout'))
        assert resposta.status_code == 302
        assert '_auth_user_id' not in client.session


@pytest.mark.django_db
class TestSecaoAtual:
    @pytest.mark.parametrize('app,url_name,esperado', [
        ('financeiro', 'cobranca_hub', 'cobranca'),
        ('financeiro', 'listar_parcelas', 'financeiro'),
        ('financeiro', 'reajustes_pendentes', 'contratos'),
        ('contratos', 'listar', 'contratos'),
        ('core', 'listar_compradores', 'cadastros'),
        ('core', 'listar_usuarios', 'administracao'),
        ('core', 'ia_custos', 'administracao'),
        ('core', 'dashboard', 'inicio'),
        ('core', 'index', 'inicio'),
        ('notificacoes', 'listar_regras', 'cobranca'),
        ('notificacoes', 'listar_templates', 'comunicacao'),
        ('notificacoes', 'listar_config_email', 'administracao'),
        ('notificacoes', 'painel_mensagens', 'comunicacao'),
        ('accounts', 'perfil', 'conta'),
        (None, None, ''),
    ])
    def test_secao_do_menu(self, app, url_name, esperado):
        assert secao_do_menu(app, url_name) == esperado

    @pytest.mark.parametrize('rota,grupo,item_topo', [
        ('financeiro:listar_parcelas', 'Financeiro', 'dd-financeiro'),
        ('notificacoes:listar_regras', 'Cobrança', 'dd-cobranca'),
        ('notificacoes:listar_templates', 'Comunicação', 'dd-notificacoes'),
    ])
    def test_destaque_e_grupo_aberto_concordam(self, client, comum, rota, grupo, item_topo):
        sidenav, topo, _ = _menus(client, comum, reverse(rota))
        assert sidenav.count('open class="menu-grupo-atual"') == 1
        i = sidenav.index('open class="menu-grupo-atual"')
        assert f'</i>{grupo}</summary>' in sidenav[i:i + 300]
        assert topo.count('class="nav-active"') == 1
        k = topo.index('class="nav-active"')
        assert f'data-target="{item_topo}"' in topo[k:k + 200]


def test_estilo_do_menu_fora_do_base():
    from pathlib import Path
    from django.conf import settings
    base = Path(settings.BASE_DIR, 'templates', 'base.html').read_text()
    assert '#mobile-sidenav summary' not in base
    assert '#mobile-sidenav summary' in Path(settings.BASE_DIR, 'static', 'css', 'custom.css').read_text()


def test_contadores_ficam_no_menu_correspondente():
    """Reajustes pendentes no item Contratos (não em Comunicação); remessa no item Cobrança."""
    from pathlib import Path
    from django.conf import settings
    base = Path(settings.BASE_DIR, 'templates', 'base.html').read_text()
    i = base.index("api_reajustes_pendentes_count")
    reajustes = base[i:base.index('.catch', i)]
    assert "getElementById('contratosDropdown')" in reajustes
    assert 'notificacoesDropdown' not in reajustes
    assert 'financeiro:reajustes_pendentes' in reajustes
    j = base.index("api_cnab_boletos_pendentes_count")
    remessa = base[j:base.index('.catch', j)]
    assert "getElementById('cobrancaDropdown')" in remessa
    assert 'id="contratosDropdown"' in base and 'id="cobrancaDropdown"' in base


@pytest.mark.django_db
def test_menu_lateral_fechado_fora_da_navegacao_por_teclado(client, comum):
    """UX04: o menu do celular fechado não recebe foco (inert); o script o libera ao abrir.
    Exceção (P3): com o protótipo do menu lateral ligado, no computador, ele fica visível e focável."""
    client.force_login(comum)
    html = client.get(reverse('financeiro:listar_parcelas')).content.decode()
    assert '<ul class="sidenav" id="mobile-sidenav" inert>' in html
    assert 'onOpenStart: function() { sn.inert = false; }' in html
    assert 'onCloseEnd: function() { sn.inert = !lateralFixo(); }' in html
    assert "return raiz.classList.contains('menu-lateral') && telaGrande.matches;" in html


@pytest.mark.django_db
class TestIntegracoesSoSuperusuario:
    """E-mail e WhatsApp são configuração global: só o superusuário abre (403 para os demais)."""
    ROTAS = ['notificacoes:listar_config_email', 'notificacoes:criar_config_email',
             'notificacoes:listar_config_whatsapp', 'notificacoes:criar_config_whatsapp',
             'notificacoes:configuracoes']

    @pytest.mark.parametrize('rota', ROTAS)
    def test_usuario_comum_recebe_403(self, client, comum, rota):
        client.force_login(comum)
        assert client.get(reverse(rota)).status_code == 403

    @pytest.mark.parametrize('rota', ROTAS)
    def test_admin_local_recebe_403(self, client, rota):
        from core.models import PerfilUsuario
        admin = User.objects.create_user('admin_local', password='x')
        PerfilUsuario.objects.update_or_create(usuario=admin, defaults={'papel': PerfilUsuario.PAPEL_ADMIN})
        client.force_login(admin)
        assert client.get(reverse(rota)).status_code == 403

    @pytest.mark.parametrize('rota', ROTAS)
    def test_superusuario_abre(self, client, superusuario, rota):
        client.force_login(superusuario)
        resp = client.get(reverse(rota), follow=True)
        # E-mail e WhatsApp: cadastro único; a "lista" abre o formulário.
        assert resp.status_code == 200

    def test_modelos_de_mensagens_seguem_abertos(self, client, comum):
        client.force_login(comum)
        assert client.get(reverse('notificacoes:listar_templates')).status_code == 200


@pytest.mark.django_db
def test_busca_visivel_no_computador(client, comum):
    _, topo, _ = _menus(client, comum)
    assert 'class="js-abrir-busca nav-busca-btn"' in topo
    assert 'Buscar contrato, comprador ou parcela…' in topo
    assert '<kbd aria-hidden="true">Ctrl K</kbd>' in topo
