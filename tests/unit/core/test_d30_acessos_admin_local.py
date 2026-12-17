"""
D30 (HU-27/HU-28) — "Acessos de Usuários" em Cadastros, com restrições.

- O administrador local só vê/cria/altera/remove acessos das imobiliárias que
  administra (as do próprio escopo), inclusive com POST montado à mão.
- Não concede administração global (superusuário/staff) e não gerencia
  acessos de quem é administrador global.
- Toda alteração de permissão gera auditoria com quem, quando, alvo e
  antes/depois (`LogAuditoria`).
"""
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import AcessoUsuario, LogAuditoria, PerfilUsuario
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContabilidadeFactory, ImobiliariaFactory,
    SuperUserFactory, UserFactory,
)

User = get_user_model()
pytestmark = pytest.mark.django_db


def _admin(user):
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


@pytest.fixture
def cenario():
    """`gestor` administra só a imobiliária A; B é da mesma contabilidade e
    C de outra; `staff` é administrador global com acesso também à A."""
    cont = ContabilidadeFactory()
    im_a = ImobiliariaFactory(contabilidade=cont)
    im_b = ImobiliariaFactory(contabilidade=cont)
    cont_c = ContabilidadeFactory()
    im_c = ImobiliariaFactory(contabilidade=cont_c)
    gestor = _admin(UserFactory())
    AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im_a)
    # segundo administrador da A, para a regra do "último administrador" não interferir
    AcessoUsuarioFactory(usuario=_admin(UserFactory()), contabilidade=cont, imobiliaria=im_a)
    comum_a = UserFactory()
    ac_comum_a = AcessoUsuarioFactory(usuario=comum_a, contabilidade=cont, imobiliaria=im_a)
    comum_b = UserFactory()
    ac_comum_b = AcessoUsuarioFactory(usuario=comum_b, contabilidade=cont, imobiliaria=im_b)
    staff = UserFactory(is_staff=True)
    ac_staff = AcessoUsuarioFactory(usuario=staff, contabilidade=cont, imobiliaria=im_a)
    su = SuperUserFactory()
    ac_su = AcessoUsuarioFactory(usuario=su, contabilidade=cont, imobiliaria=im_a)
    return {'cont': cont, 'im_a': im_a, 'im_b': im_b, 'cont_c': cont_c, 'im_c': im_c,
            'gestor': gestor, 'comum_a': comum_a, 'ac_comum_a': ac_comum_a,
            'comum_b': comum_b, 'ac_comum_b': ac_comum_b,
            'staff': staff, 'ac_staff': ac_staff, 'su': su, 'ac_su': ac_su}


def _login(client, user):
    client.force_login(user)
    return client


# ── Escopo: só as imobiliárias que administra ───────────────────────────────
class TestEscopoDoAdministradorLocal:
    def test_lista_de_acessos_so_do_escopo(self, client, cenario):
        r = _login(client, cenario['gestor']).get(reverse('core:listar_acessos'))
        ids = {a.pk for a in r.context['acessos']}
        assert cenario['ac_comum_a'].pk in ids
        assert cenario['ac_comum_b'].pk not in ids

    def test_criar_acesso_em_imobiliaria_fora_do_escopo(self, client, cenario):
        r = _login(client, cenario['gestor']).post(reverse('core:criar_acesso'), {
            'usuario': cenario['comum_a'].pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_b'].pk, 'pode_editar': 'on'})
        assert r.status_code == 200 and r.context['form'].errors
        assert not AcessoUsuario.objects.filter(
            usuario=cenario['comum_a'], imobiliaria=cenario['im_b']).exists()

    def test_alterar_acesso_fora_do_escopo_404(self, client, cenario):
        ac = cenario['ac_comum_b']
        r = _login(client, cenario['gestor']).post(reverse('core:editar_acesso', args=[ac.pk]), {
            'usuario': ac.usuario_id, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_b'].pk, 'pode_editar': 'on', 'pode_excluir': 'on'})
        assert r.status_code == 404
        ac.refresh_from_db()
        assert ac.pode_excluir is False

    def test_remover_acesso_fora_do_escopo_404(self, client, cenario):
        ac = cenario['ac_comum_b']
        r = _login(client, cenario['gestor']).post(reverse('core:excluir_acesso', args=[ac.pk]))
        assert r.status_code == 404
        ac.refresh_from_db()
        assert ac.ativo is True

    def test_api_de_imobiliarias_nao_lista_contabilidade_alheia(self, client, cenario):
        c = _login(client, cenario['gestor'])
        r = c.get(reverse('core:api_imobiliarias_contabilidade', args=[cenario['cont_c'].pk]))
        assert r.status_code == 404
        r = c.get(reverse('core:api_imobiliarias_contabilidade', args=[cenario['cont'].pk]))
        nomes = {i['id'] for i in r.json()['imobiliarias']}
        assert nomes == {cenario['im_a'].pk}

    def test_api_de_imobiliarias_admin_global_ve_todas(self, client, cenario):
        r = _login(client, cenario['su']).get(
            reverse('core:api_imobiliarias_contabilidade', args=[cenario['cont'].pk]))
        ids = {i['id'] for i in r.json()['imobiliarias']}
        assert {cenario['im_a'].pk, cenario['im_b'].pk} <= ids


# ── Não concede nem gerencia administração global ───────────────────────────
class TestSemAdministracaoGlobal:
    def test_nao_ve_acessos_de_administrador_global(self, client, cenario):
        r = _login(client, cenario['gestor']).get(reverse('core:listar_acessos'))
        donos = {a.usuario_id for a in r.context['acessos']}
        assert cenario['staff'].pk not in donos and cenario['su'].pk not in donos
        r = client.get(reverse('core:listar_usuarios'))
        ids = {u.pk for u in r.context['usuarios']}
        assert cenario['staff'].pk not in ids and cenario['su'].pk not in ids
        assert cenario['comum_a'].pk in ids

    @pytest.mark.parametrize('chave', ['ac_staff', 'ac_su'])
    def test_nao_altera_acesso_de_administrador_global(self, client, cenario, chave):
        ac = cenario[chave]
        r = _login(client, cenario['gestor']).post(reverse('core:editar_acesso', args=[ac.pk]), {
            'usuario': ac.usuario_id, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': ''})
        assert r.status_code == 404
        ac.refresh_from_db()
        assert ac.pode_editar is True

    @pytest.mark.parametrize('chave', ['ac_staff', 'ac_su'])
    def test_nao_remove_acesso_de_administrador_global(self, client, cenario, chave):
        ac = cenario[chave]
        r = _login(client, cenario['gestor']).post(reverse('core:excluir_acesso', args=[ac.pk]))
        assert r.status_code == 404
        ac.refresh_from_db()
        assert ac.ativo is True

    def test_nao_concede_acesso_a_administrador_global(self, client, cenario):
        staff_sem_acesso = UserFactory(is_staff=True)
        r = _login(client, cenario['gestor']).post(reverse('core:criar_acesso'), {
            'usuario': staff_sem_acesso.pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on'})
        assert r.status_code == 200 and 'usuario' in r.context['form'].errors
        assert not AcessoUsuario.objects.filter(usuario=staff_sem_acesso).exists()

    def test_api_de_acessos_nao_expoe_administrador_global(self, client, cenario):
        r = _login(client, cenario['gestor']).get(
            reverse('core:api_acessos_usuario', args=[cenario['staff'].pk]))
        assert r.status_code == 404

    def test_reenvio_de_convite_para_administrador_global_404(self, client, cenario):
        r = _login(client, cenario['gestor']).post(
            reverse('core:reenviar_convite_usuario', args=[cenario['staff'].pk]))
        assert r.status_code == 404

    def test_post_forjado_nao_cria_superusuario_nem_staff(self, client, cenario):
        r = _login(client, cenario['gestor']).post(reverse('core:criar_usuario'), {
            'first_name': 'Bia', 'last_name': 'S', 'email': 'bia@x.com',
            'senha1': 'Contab@2026', 'senha2': 'Contab@2026', 'is_admin': 'on',
            'is_staff': 'on', 'is_superuser': 'on', 'user_permissions': '1', 'groups': '1',
            f'imob_{cenario["im_a"].id}': 'on'})
        assert r.status_code == 302
        novo = User.objects.get(email='bia@x.com')
        assert not novo.is_staff and not novo.is_superuser
        # só a permissão automática de consulta de índices (D14), nada do POST
        assert set(novo.user_permissions.values_list('codename', flat=True)) <= {'view_indicereajuste'}
        assert not novo.groups.exists()
        # "Administrador" aqui é o perfil local (gerencia usuários do escopo), não o global
        assert novo.perfil.papel == PerfilUsuario.PAPEL_ADMIN
        assert set(novo.acessos.values_list('imobiliaria_id', flat=True)) == {cenario['im_a'].pk}

    def test_admin_local_nao_desativa_conta(self, client, cenario):
        r = _login(client, cenario['gestor']).post(
            reverse('core:desativar_usuario', args=[cenario['comum_a'].pk]))
        assert r.status_code == 403
        cenario['comum_a'].refresh_from_db()
        assert cenario['comum_a'].is_active

    def test_admin_local_nao_entra_no_painel_administrativo(self, client, cenario):
        r = _login(client, cenario['gestor']).get('/admin/auth/user/')
        assert r.status_code == 302 and '/admin/login/' in r['Location']


# ── Auditoria: quem, quando, alvo, antes/depois ─────────────────────────────
def _ultimo_log(acao, **filtros):
    return LogAuditoria.objects.filter(acao=acao, **filtros).order_by('-pk').first()


class TestAuditoriaDePermissoes:
    def _confere(self, log, responsavel, alvo):
        assert log is not None
        assert log.usuario == responsavel            # quem
        assert log.timestamp is not None             # quando
        assert log.dados['usuario_id'] == alvo.pk    # alvo
        assert 'antes' in log.dados and 'depois' in log.dados
        assert log.dados['responsavel_id'] == responsavel.pk

    def test_criar_acesso(self, client, cenario):
        outro = UserFactory()
        AcessoUsuarioFactory(usuario=outro, contabilidade=cenario['cont'], imobiliaria=cenario['im_a'])
        im_a2 = ImobiliariaFactory(contabilidade=cenario['cont'])
        AcessoUsuarioFactory(usuario=cenario['gestor'], contabilidade=cenario['cont'], imobiliaria=im_a2)
        r = _login(client, cenario['gestor']).post(reverse('core:criar_acesso'), {
            'usuario': outro.pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': im_a2.pk, 'pode_editar': 'on'})
        assert r.status_code == 302
        log = _ultimo_log('ACESSO_CONCEDIDO', entidade='AcessoUsuario')
        self._confere(log, cenario['gestor'], outro)
        assert log.dados['antes'] is None
        assert log.dados['depois']['imobiliaria_id'] == im_a2.pk

    def test_alterar_acesso(self, client, cenario):
        ac = cenario['ac_comum_a']
        r = _login(client, cenario['gestor']).post(reverse('core:editar_acesso', args=[ac.pk]), {
            'usuario': ac.usuario_id, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on', 'pode_excluir': 'on'})
        assert r.status_code == 302
        log = _ultimo_log('ACESSO_ALTERADO', entidade='AcessoUsuario', entidade_pk=ac.pk)
        self._confere(log, cenario['gestor'], cenario['comum_a'])
        assert log.dados['antes']['pode_excluir'] is False
        assert log.dados['depois']['pode_excluir'] is True

    def test_remover_acesso(self, client, cenario):
        ac = cenario['ac_comum_a']
        r = _login(client, cenario['gestor']).post(reverse('core:excluir_acesso', args=[ac.pk]))
        assert r.status_code == 302
        log = _ultimo_log('ACESSO_REVOGADO', entidade_pk=ac.pk)
        self._confere(log, cenario['gestor'], cenario['comum_a'])
        assert log.dados['antes']['ativo'] is True and log.dados['depois']['ativo'] is False

    def test_desativar_e_reativar_conta(self, client, cenario):
        su = cenario['su']
        c = _login(client, su)
        c.post(reverse('core:desativar_usuario', args=[cenario['comum_a'].pk]))
        log = _ultimo_log('USUARIO_DESATIVADO')
        self._confere(log, su, cenario['comum_a'])
        assert log.dados['antes'] == {'is_active': True}
        c.post(reverse('core:reativar_usuario', args=[cenario['comum_a'].pk]))
        log = _ultimo_log('USUARIO_REATIVADO')
        self._confere(log, su, cenario['comum_a'])
        assert log.dados['depois'] == {'is_active': True}

    def test_tentativa_fora_do_escopo_fica_registrada(self, client, cenario):
        _login(client, cenario['gestor']).post(reverse('core:criar_acesso'), {
            'usuario': cenario['comum_a'].pk, 'contabilidade': cenario['cont_c'].pk,
            'imobiliaria': cenario['im_c'].pk, 'pode_editar': 'on'})
        assert _ultimo_log('ACESSO_NEGADO_ESCOPO', usuario=cenario['gestor']) is not None

    def test_painel_administrativo_audita_staff_e_superusuario(self, client, cenario):
        su = cenario['su']
        alvo = cenario['comum_a']
        r = _login(client, su).post(reverse('admin:auth_user_change', args=[alvo.pk]), {
            'username': alvo.username, 'first_name': alvo.first_name, 'last_name': alvo.last_name,
            'email': alvo.email, 'is_active': 'on', 'is_staff': 'on',
            'last_login_0': '', 'last_login_1': '',
            'date_joined_0': '01/01/2026', 'date_joined_1': '10:00:00',
        })
        assert r.status_code == 302, r.context['adminform'].form.errors if r.context else r
        alvo.refresh_from_db()
        assert alvo.is_staff
        log = _ultimo_log('ACESSO_ALTERADO', entidade='User', entidade_pk=alvo.pk)
        self._confere(log, su, alvo)
        assert log.dados['antes']['is_staff'] is False
        assert log.dados['depois']['is_staff'] is True

    def test_painel_administrativo_audita_perfil(self, client, cenario):
        su = cenario['su']
        perfil = cenario['comum_a'].perfil
        r = _login(client, su).post(reverse('admin:core_perfilusuario_change', args=[perfil.pk]), {
            'usuario': perfil.usuario_id, 'papel': PerfilUsuario.PAPEL_ADMIN})
        assert r.status_code == 302
        log = _ultimo_log('ACESSO_ALTERADO', entidade='PerfilUsuario', entidade_pk=perfil.pk)
        self._confere(log, su, cenario['comum_a'])
        assert log.dados['antes'] == {'papel': PerfilUsuario.PAPEL_COMUM}
        assert log.dados['depois'] == {'papel': PerfilUsuario.PAPEL_ADMIN}
