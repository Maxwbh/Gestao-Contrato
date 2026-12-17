"""
D30 (revisão 2) — staff deixa de ser administrador global.

- Só o superusuário tem administração global irrestrita.
- Staff entra no Django admin conforme as permissões concedidas; no resto do
  sistema o escopo vem dos seus `AcessoUsuario`, como qualquer usuário:
  sem acesso não vê dados de imobiliária nenhuma; com acesso à A vê só a A.
- Ações antes liberadas a staff como "administrador global" passam a exigir
  superusuário ou a permissão Django específica da ação.
- O administrador local continua sem ver/alterar staff ou superusuário.
"""
import io

import pytest
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.urls import reverse

from core.hashids_utils import encode_id
from core.models import (
    AcessoUsuario, PerfilUsuario, compradores_visiveis, get_contabilidades_usuario,
    get_imobiliarias_usuario, pode_gerenciar_usuarios, usuario_pode_editar,
    usuario_tem_acesso_imobiliaria, usuario_tem_permissao_total, usuarios_elegiveis_para_acesso,
)
from notificacoes.models import Notificacao
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContabilidadeFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory, NotificacaoFactory, ParcelaFactory, SuperUserFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


def _admin_local(user):
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


@pytest.fixture
def cen():
    cont = ContabilidadeFactory()
    im_a = ImobiliariaFactory(contabilidade=cont)
    im_b = ImobiliariaFactory(contabilidade=cont)
    contrato_a = ContratoFactory(imobiliaria=im_a, imovel=ImovelFactory(imobiliaria=im_a))
    contrato_b = ContratoFactory(imobiliaria=im_b, imovel=ImovelFactory(imobiliaria=im_b))
    parcela_a = ParcelaFactory(contrato=contrato_a)
    parcela_b = ParcelaFactory(contrato=contrato_b)
    notif_a = NotificacaoFactory(parcela=parcela_a)
    notif_b = NotificacaoFactory(parcela=parcela_b)
    Notificacao.objects.filter(pk=notif_a.pk).update(imobiliaria=im_a, contabilidade=cont)
    Notificacao.objects.filter(pk=notif_b.pk).update(imobiliaria=im_b, contabilidade=cont)
    staff_sem = UserFactory(is_staff=True)
    staff_a = UserFactory(is_staff=True)
    AcessoUsuarioFactory(usuario=staff_a, contabilidade=cont, imobiliaria=im_a)
    su = SuperUserFactory()
    return {'cont': cont, 'im_a': im_a, 'im_b': im_b, 'contrato_a': contrato_a,
            'contrato_b': contrato_b, 'notif_a': notif_a, 'notif_b': notif_b,
            'staff_sem': staff_sem, 'staff_a': staff_a, 'su': su}


class TestRegraCentral:
    def test_so_superusuario_tem_permissao_total(self, cen):
        assert usuario_tem_permissao_total(cen['su']) is True
        assert usuario_tem_permissao_total(cen['staff_sem']) is False
        assert usuario_tem_permissao_total(cen['staff_a']) is False

    def test_staff_sem_acesso_nao_ve_imobiliaria_nenhuma(self, cen):
        u = cen['staff_sem']
        assert not get_imobiliarias_usuario(u).exists()
        assert not get_contabilidades_usuario(u).exists()
        assert not usuario_tem_acesso_imobiliaria(u, cen['im_a'])
        assert not usuario_pode_editar(u, cen['im_a'])
        assert not compradores_visiveis(u).exists()
        assert not Notificacao.objects.visiveis_para(u).exists()

    def test_staff_com_acesso_a_ve_so_a(self, cen):
        u = cen['staff_a']
        assert set(get_imobiliarias_usuario(u)) == {cen['im_a']}
        assert usuario_tem_acesso_imobiliaria(u, cen['im_a'])
        assert not usuario_tem_acesso_imobiliaria(u, cen['im_b'])
        assert set(compradores_visiveis(u)) == {cen['contrato_a'].comprador}
        assert set(Notificacao.objects.visiveis_para(u)) == {cen['notif_a']}

    def test_superusuario_ve_tudo(self, cen):
        u = cen['su']
        assert {cen['im_a'], cen['im_b']} <= set(get_imobiliarias_usuario(u))
        assert {cen['notif_a'], cen['notif_b']} <= set(Notificacao.objects.visiveis_para(u))
        assert {cen['contrato_a'].comprador, cen['contrato_b'].comprador} <= set(compradores_visiveis(u))

    def test_financeiro_escopo_de_contratos(self, cen):
        from financeiro.views import _contratos_do_usuario, _imobs_para_usuario
        assert not _contratos_do_usuario(cen['staff_sem']).exists()
        assert not _imobs_para_usuario(cen['staff_sem']).exists()
        assert set(_contratos_do_usuario(cen['staff_a'])) == {cen['contrato_a']}
        assert {cen['contrato_a'], cen['contrato_b']} <= set(_contratos_do_usuario(cen['su']))


class TestTelas:
    def test_lista_de_contratos(self, client, cen):
        url = reverse('contratos:listar')
        client.force_login(cen['staff_sem'])
        assert list(client.get(url).context['contratos']) == []
        client.force_login(cen['staff_a'])
        assert set(client.get(url).context['contratos']) == {cen['contrato_a']}
        client.force_login(cen['su'])
        assert {cen['contrato_a'], cen['contrato_b']} <= set(client.get(url).context['contratos'])

    def test_contrato_de_outra_imobiliaria_bloqueado_para_staff(self, client, cen):
        client.force_login(cen['staff_a'])
        url_b = reverse('contratos:detalhe', kwargs={'hid': encode_id(cen['contrato_b'].pk)})
        assert client.get(url_b).status_code in (403, 404)
        url_a = reverse('contratos:detalhe', kwargs={'hid': encode_id(cen['contrato_a'].pk)})
        assert client.get(url_a).status_code == 200
        client.force_login(cen['su'])
        assert client.get(url_b).status_code == 200

    @pytest.mark.parametrize('nome', ['core:configuracoes_sistema', 'core:auditoria_log'])
    def test_telas_de_administracao_global(self, client, cen, nome):
        client.force_login(cen['staff_a'])
        assert client.get(reverse(nome)).status_code == 403
        client.force_login(cen['su'])
        assert client.get(reverse(nome)).status_code == 200

    def test_auditoria_com_permissao_especifica(self, client, cen):
        u = cen['staff_sem']
        u.user_permissions.add(Permission.objects.get(
            codename='view_logauditoria', content_type__app_label='core'))
        client.force_login(u)
        assert client.get(reverse('core:auditoria_log')).status_code == 200

    def test_dados_de_teste_so_superusuario(self, client, cen, settings):
        settings.DEBUG = False
        client.force_login(cen['staff_a'])
        resp = client.get(reverse('core:pagina_dados_teste'))
        assert resp.status_code == 302 and resp.url == reverse('core:dashboard')
        assert client.post(reverse('core:limpar_dados_teste'), {}).status_code == 403

    def test_menu_administracao_so_superusuario_e_django_admin_para_staff(self, client, cen):
        client.force_login(cen['staff_a'])
        html = client.get(reverse('core:dashboard')).content.decode()
        assert reverse('core:configuracoes_sistema') not in html
        assert reverse('core:auditoria_log') not in html
        assert 'href="/admin/"' in html
        client.force_login(cen['su'])
        html = client.get(reverse('core:dashboard')).content.decode()
        assert reverse('core:configuracoes_sistema') in html

    def test_staff_continua_no_django_admin(self, client, cen):
        client.force_login(cen['staff_sem'])
        assert client.get('/admin/').status_code == 200


class TestAcoes:
    def test_poligono_exige_permissao_de_alterar_imovel(self, client, cen):
        imovel = cen['contrato_a'].imovel
        url = reverse('core:api_poligono_imovel', kwargs={'pk': imovel.pk})
        corpo = '{"vertices": [{"lat": -19.4, "lng": -44.2}, {"lat": -19.5, "lng": -44.2}, {"lat": -19.5, "lng": -44.3}]}'
        client.force_login(cen['staff_a'])
        assert client.post(url, corpo, content_type='application/json').status_code == 403
        cen['staff_a'].user_permissions.add(Permission.objects.get(
            codename='change_imovel', content_type__app_label='core'))
        client.force_login(cen['staff_a'])
        assert client.post(url, corpo, content_type='application/json').status_code == 200
        # imóvel de outra imobiliária continua 404, mesmo com a permissão
        url_b = reverse('core:api_poligono_imovel', kwargs={'pk': cen['contrato_b'].imovel.pk})
        assert client.post(url_b, corpo, content_type='application/json').status_code == 404

    def test_planta_do_loteamento_so_superusuario(self, client, cen):
        url = reverse('core:api_overlay_loteamento', kwargs={'nome': 'Loteamento X'})
        client.force_login(cen['staff_a'])
        assert client.post(url, {}).status_code == 403
        client.force_login(cen['su'])
        assert client.post(url, {}).status_code == 400  # passou da permissão; faltam campos

    def test_staff_nao_valida_vinculo_nem_gerencia_usuarios(self, cen):
        from portal_comprador.vinculos import pode_decidir_vinculos
        assert not pode_gerenciar_usuarios(cen['staff_a'])
        assert not pode_decidir_vinculos(cen['staff_a'])
        assert pode_decidir_vinculos(cen['su'])
        # staff com papel de administrador local administra só o próprio escopo
        _admin_local(cen['staff_a'])
        assert pode_decidir_vinculos(cen['staff_a'])

    def test_staff_so_atende_whatsapp_com_a_permissao_no_acesso(self, cen):
        from notificacoes.atendimento_whatsapp import imobiliarias_que_atende, pode_atender
        assert not pode_atender(cen['staff_a'], cen['im_a'].pk)
        assert not imobiliarias_que_atende(cen['staff_sem']).exists()
        AcessoUsuario.objects.filter(usuario=cen['staff_a']).update(pode_atender_whatsapp=True)
        assert pode_atender(cen['staff_a'], cen['im_a'].pk)
        assert not pode_atender(cen['staff_a'], cen['im_b'].pk)
        assert pode_atender(cen['su'], cen['im_b'].pk)


class TestAdministradorLocal:
    def test_nao_ve_staff_nem_superusuario(self, client, cen):
        gestor = _admin_local(UserFactory())
        AcessoUsuarioFactory(usuario=gestor, contabilidade=cen['cont'], imobiliaria=cen['im_a'])
        AcessoUsuarioFactory(usuario=cen['su'], contabilidade=cen['cont'], imobiliaria=cen['im_a'])
        elegiveis = set(usuarios_elegiveis_para_acesso(gestor))
        assert cen['staff_a'] not in elegiveis and cen['su'] not in elegiveis
        # nem por POST montado à mão: o acesso do staff fica fora do escopo (404)
        ac_staff = AcessoUsuario.objects.get(usuario=cen['staff_a'])
        client.force_login(gestor)
        resp = client.post(reverse('core:excluir_acesso', kwargs={'pk': ac_staff.pk}))
        assert resp.status_code in (403, 404)
        assert AcessoUsuario.objects.get(pk=ac_staff.pk).ativo is True

    def test_staff_administrador_local_tambem_nao_gerencia_privilegiados(self, cen):
        gestor_staff = _admin_local(cen['staff_a'])
        AcessoUsuarioFactory(usuario=cen['su'], contabilidade=cen['cont'], imobiliaria=cen['im_a'])
        outro_staff = UserFactory(is_staff=True)
        AcessoUsuarioFactory(usuario=outro_staff, contabilidade=cen['cont'], imobiliaria=cen['im_a'])
        comum = UserFactory()
        AcessoUsuarioFactory(usuario=comum, contabilidade=cen['cont'], imobiliaria=cen['im_a'])
        elegiveis = set(usuarios_elegiveis_para_acesso(gestor_staff))
        assert comum in elegiveis
        assert cen['su'] not in elegiveis and outro_staff not in elegiveis


class TestComandoDeConferencia:
    def test_lista_staff_nao_superusuario_e_acessos(self, cen):
        saida = io.StringIO()
        call_command('relatorio_staff_acessos', stdout=saida)
        texto = saida.getvalue()
        assert cen['staff_sem'].username in texto
        assert cen['staff_a'].username in texto
        assert cen['su'].username not in texto
        assert f"Imobiliária {cen['im_a'].nome}" in texto
        assert 'SEM ACESSO ATIVO' in texto
        assert 'Total: 2 usuário(s) staff não superusuário(s); 1 sem acesso ativo.' in texto

    def test_csv(self, cen):
        saida = io.StringIO()
        call_command('relatorio_staff_acessos', '--csv', stdout=saida)
        linhas = saida.getvalue().strip().splitlines()
        assert linhas[0].startswith('usuario_id,usuario,')
        por_usuario = {li.split(',')[1]: li for li in linhas[1:]}
        assert por_usuario[cen['staff_sem'].username].endswith(',sim')
        assert por_usuario[cen['staff_a'].username].endswith(',não')
