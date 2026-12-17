"""
HU-28 (28.3 / 28.6) — escopo e ciclo de vida na gestão de usuários.

Cobre: desativação global só pelo administrador global (nunca de superuser
por não-superuser), escopo das telas/API de acessos e do reenvio de convite,
auditoria da revogação de vínculo local, proteção do último administrador da
imobiliária e recusa (sem gravar nada) de POST com imobiliária fora do escopo.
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
    """Duas imobiliárias (A e B, mesma contabilidade) e uma C de outra contabilidade.

    `gestor` é ADMIN não-global só na A; `colega_b` é ADMIN só na B (fora do
    escopo do gestor).
    """
    cont = ContabilidadeFactory()
    im_a = ImobiliariaFactory(contabilidade=cont)
    im_b = ImobiliariaFactory(contabilidade=cont)
    cont_c = ContabilidadeFactory()
    im_c = ImobiliariaFactory(contabilidade=cont_c)
    gestor = _admin(UserFactory())
    AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im_a)
    colega_b = _admin(UserFactory())
    ac_b = AcessoUsuarioFactory(usuario=colega_b, contabilidade=cont, imobiliaria=im_b)
    return {'cont': cont, 'im_a': im_a, 'im_b': im_b, 'cont_c': cont_c, 'im_c': im_c,
            'gestor': gestor, 'colega_b': colega_b, 'ac_b': ac_b}


# ── item 1: desativação global ──────────────────────────────────────────────
class TestDesativacaoGlobal:
    def test_admin_local_nao_desativa_conta(self, client, cenario):
        alvo = UserFactory()
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:desativar_usuario', args=[alvo.pk]))
        assert r.status_code == 403
        alvo.refresh_from_db()
        assert alvo.is_active is True
        assert LogAuditoria.objects.filter(acao='ACESSO_NEGADO_ESCOPO',
                                           usuario=cenario['gestor']).exists()

    def test_admin_local_nao_desativa_usuario_de_outra_imobiliaria(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:desativar_usuario', args=[cenario['colega_b'].pk]))
        assert r.status_code in (403, 404)
        cenario['colega_b'].refresh_from_db()
        assert cenario['colega_b'].is_active is True

    def test_admin_local_nao_desativa_superuser(self, client, cenario):
        su = SuperUserFactory()
        client.force_login(cenario['gestor'])
        client.post(reverse('core:desativar_usuario', args=[su.pk]))
        su.refresh_from_db()
        assert su.is_active is True

    def test_staff_nao_desativa_superuser(self, client):
        staff = UserFactory(is_staff=True)
        su = SuperUserFactory()
        client.force_login(staff)
        r = client.post(reverse('core:desativar_usuario', args=[su.pk]))
        assert r.status_code == 403
        su.refresh_from_db()
        assert su.is_active is True

    def test_admin_global_desativa(self, client, cenario):
        alvo = UserFactory()
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('core:desativar_usuario', args=[alvo.pk]))
        alvo.refresh_from_db()
        assert alvo.is_active is False

    def test_superuser_desativa_superuser(self, client):
        su1, su2 = SuperUserFactory(), SuperUserFactory()
        client.force_login(su1)
        client.post(reverse('core:desativar_usuario', args=[su2.pk]))
        su2.refresh_from_db()
        assert su2.is_active is False

    def test_lista_nao_mostra_desativar_para_admin_local(self, client, cenario):
        alvo = UserFactory()
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_usuarios'))
        assert reverse('core:desativar_usuario', args=[alvo.pk]) not in r.content.decode()


# ── item 2: escopo das telas/API de acessos + auditoria da revogação ────────
class TestEscopoAcessos:
    def test_listagem_so_mostra_escopo(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_acessos'))
        ids = {a.pk for a in r.context['acessos']}
        assert cenario['ac_b'].pk not in ids
        assert AcessoUsuario.objects.get(usuario=cenario['gestor']).pk in ids
        assert r.context['total_acessos'] == 1

    def test_editar_acesso_fora_do_escopo_404(self, client, cenario):
        client.force_login(cenario['gestor'])
        url = reverse('core:editar_acesso', args=[cenario['ac_b'].pk])
        assert client.get(url).status_code == 404
        r = client.post(url, {'usuario': cenario['colega_b'].pk,
                              'contabilidade': cenario['cont'].pk,
                              'imobiliaria': cenario['im_b'].pk,
                              'pode_editar': 'on', 'pode_excluir': 'on'})
        assert r.status_code == 404
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].pode_excluir is False

    def test_excluir_acesso_fora_do_escopo_404(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:excluir_acesso', args=[cenario['ac_b'].pk]))
        assert r.status_code == 404
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].ativo is True

    def test_api_acessos_filtra_escopo(self, client, cenario):
        # colega_b também tem um acesso na A (escopo do gestor) além da B.
        AcessoUsuarioFactory(usuario=cenario['colega_b'], contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:api_acessos_usuario', args=[cenario['colega_b'].pk]))
        assert r.status_code == 200
        imobs = {a['imobiliaria']['id'] for a in r.json()['acessos']}
        assert imobs == {cenario['im_a'].pk}

    def test_api_acessos_usuario_fora_do_escopo_404(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:api_acessos_usuario', args=[cenario['colega_b'].pk]))
        assert r.status_code == 404

    def test_revogacao_registra_auditoria(self, client, cenario):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        client.post(reverse('core:excluir_acesso', args=[ac.pk]))
        ac.refresh_from_db()
        assert ac.ativo is False
        log = LogAuditoria.objects.get(acao='ACESSO_REVOGADO')
        assert log.usuario == cenario['gestor']
        assert log.entidade == 'AcessoUsuario' and log.entidade_pk == ac.pk
        assert alvo.username in log.descricao
        assert cenario['im_a'].nome in log.descricao
        assert 'Usuário comum' in log.descricao

    def test_revogar_vinculo_a_preserva_b(self, client, cenario):
        """Cenário da HU: com vínculos A e B, revogar apenas A preserva B e a conta."""
        alvo = UserFactory()
        ac_a = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                    imobiliaria=cenario['im_a'])
        ac_b = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                    imobiliaria=cenario['im_b'])
        client.force_login(cenario['gestor'])
        client.post(reverse('core:excluir_acesso', args=[ac_a.pk]))
        ac_a.refresh_from_db(); ac_b.refresh_from_db(); alvo.refresh_from_db()
        assert ac_a.ativo is False and ac_b.ativo is True and alvo.is_active is True


# ── item 3: reenvio de convite com escopo ───────────────────────────────────
class TestReenvioConvite:
    def test_fora_do_escopo_404(self, client, cenario, mailoutbox):
        cenario['colega_b'].set_unusable_password()
        cenario['colega_b'].save()
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:reenviar_convite_usuario', args=[cenario['colega_b'].pk]))
        assert r.status_code == 404
        assert len(mailoutbox) == 0

    def test_no_escopo_reenvia(self, client, cenario, mailoutbox):
        alvo = UserFactory(email='alvo@x.com')
        alvo.set_unusable_password()
        alvo.save()
        AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        r = client.post(reverse('core:reenviar_convite_usuario', args=[alvo.pk]))
        assert r.status_code == 302
        assert len(mailoutbox) == 1


# ── item 4: último administrador da imobiliária ─────────────────────────────
class TestUltimoAdministrador:
    def test_nao_revoga_ultimo_admin(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.post(reverse('core:excluir_acesso', args=[cenario['ac_b'].pk]), follow=True)
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].ativo is True
        assert 'último administrador' in r.content.decode()
        assert not LogAuditoria.objects.filter(acao='ACESSO_REVOGADO').exists()

    def test_revoga_admin_quando_ha_outro(self, client, cenario):
        outro = _admin(UserFactory())
        AcessoUsuarioFactory(usuario=outro, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_b'])
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('core:excluir_acesso', args=[cenario['ac_b'].pk]))
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].ativo is False

    def test_admin_inativo_nao_conta(self, client, cenario):
        outro = _admin(UserFactory(is_active=False))
        AcessoUsuarioFactory(usuario=outro, contabilidade=cenario['cont'],
                             imobiliaria=cenario['im_b'])
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('core:excluir_acesso', args=[cenario['ac_b'].pk]))
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].ativo is True

    def test_nao_desativa_ultimo_admin(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.post(reverse('core:desativar_usuario', args=[cenario['colega_b'].pk]),
                        follow=True)
        cenario['colega_b'].refresh_from_db()
        assert cenario['colega_b'].is_active is True
        assert 'último administrador' in r.content.decode()

    def test_nao_move_ultimo_admin_para_outra_imobiliaria(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('core:editar_acesso', args=[cenario['ac_b'].pk]), {
            'usuario': cenario['colega_b'].pk, 'contabilidade': cenario['cont'].pk,
            'imobiliaria': cenario['im_a'].pk, 'pode_editar': 'on'})
        cenario['ac_b'].refresh_from_db()
        assert cenario['ac_b'].imobiliaria_id == cenario['im_b'].pk


# ── item 5: POST com imobiliária fora do escopo ─────────────────────────────
class TestPostForaDoEscopo:
    def test_criar_acesso_fora_do_escopo(self, client, cenario, caplog):
        alvo = UserFactory()
        client.force_login(cenario['gestor'])
        with caplog.at_level('WARNING', logger='core.forms'):
            r = client.post(reverse('core:criar_acesso'), {
                'usuario': alvo.pk, 'contabilidade': cenario['cont_c'].pk,
                'imobiliaria': cenario['im_c'].pk, 'pode_editar': 'on'})
        assert r.status_code == 200
        assert r.context['form'].errors
        assert not AcessoUsuario.objects.filter(usuario=alvo).exists()
        assert 'fora do escopo' in caplog.text
        assert LogAuditoria.objects.filter(acao='ACESSO_NEGADO_ESCOPO',
                                           usuario=cenario['gestor']).exists()

    def test_editar_acesso_para_imob_fora_do_escopo(self, client, cenario, caplog):
        alvo = UserFactory()
        ac = AcessoUsuarioFactory(usuario=alvo, contabilidade=cenario['cont'],
                                  imobiliaria=cenario['im_a'])
        client.force_login(cenario['gestor'])
        with caplog.at_level('WARNING', logger='core.forms'):
            r = client.post(reverse('core:editar_acesso', args=[ac.pk]), {
                'usuario': alvo.pk, 'contabilidade': cenario['cont'].pk,
                'imobiliaria': cenario['im_b'].pk, 'pode_editar': 'on'})
        assert r.status_code == 200
        assert r.context['form'].errors
        ac.refresh_from_db()
        assert ac.imobiliaria_id == cenario['im_a'].pk
        assert 'fora do escopo' in caplog.text
        assert LogAuditoria.objects.filter(acao='ACESSO_NEGADO_ESCOPO').exists()

    def test_novo_usuario_com_imob_fora_do_escopo_nao_grava(self, client, cenario, caplog):
        client.force_login(cenario['gestor'])
        data = {'first_name': 'Ana', 'last_name': 'R', 'email': 'ana@x.com',
                'senha1': 'Contab@2026', 'senha2': 'Contab@2026',
                f'imob_{cenario["im_a"].id}': 'on', f'imob_{cenario["im_b"].id}': 'on'}
        with caplog.at_level('WARNING', logger='core.forms'):
            r = client.post(reverse('core:criar_usuario'), data)
        assert r.status_code == 200
        assert r.context['form'].errors
        assert not User.objects.filter(email='ana@x.com').exists()
        assert 'fora do escopo' in caplog.text
        assert LogAuditoria.objects.filter(acao='ACESSO_NEGADO_ESCOPO').exists()
