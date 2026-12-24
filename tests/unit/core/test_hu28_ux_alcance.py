"""
HU-28 — revisão de UX (entrega "Prevenção de erros").

Antes de confirmar, o gestor vê o alcance: organização(ões), imobiliárias em
que a pessoa perde o acesso, as que são preservadas e a consequência. Revogar
acesso (local) e desativar usuário (global) são ações separadas. A prévia
(GET) não grava nada e mostra exatamente o que o POST faz.
"""
import re

import pytest
from django.urls import reverse

from core.models import AcessoUsuario, LogAuditoria, PerfilUsuario
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContabilidadeFactory, ImobiliariaFactory, UserFactory,
)

pytestmark = pytest.mark.django_db


def _admin(user):
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


def _secao(html, id_):
    m = re.search(rf'id="{id_}">(.*?)</ul>', html, re.S)
    assert m, id_
    return m.group(1)


@pytest.fixture
def cenario():
    cont = ContabilidadeFactory(nome='Contabilidade Alfa')
    im_a = ImobiliariaFactory(contabilidade=cont, nome='Imobiliária Aurora')
    im_b = ImobiliariaFactory(contabilidade=cont, nome='Imobiliária Boreal')
    gestor = _admin(UserFactory())
    AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im_a)
    alvo = UserFactory(first_name='Paula', last_name='Souza')
    ac_a = AcessoUsuarioFactory(usuario=alvo, contabilidade=cont, imobiliaria=im_a)
    ac_b = AcessoUsuarioFactory(usuario=alvo, contabilidade=cont, imobiliaria=im_b)
    return {'cont': cont, 'im_a': im_a, 'im_b': im_b, 'gestor': gestor,
            'alvo': alvo, 'ac_a': ac_a, 'ac_b': ac_b}


class TestConfirmacaoDesativar:
    def test_get_mostra_alcance_sem_gravar(self, client, cenario):
        client.raise_request_exception = True
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:desativar_usuario', args=[cenario['alvo'].pk]))
        assert r.status_code == 200
        html = r.content.decode()
        assert 'Paula Souza' in html
        assert 'Contabilidade Alfa' in html
        perde = _secao(html, 'perde-acesso')
        assert 'Imobiliária Aurora' in perde and 'Imobiliária Boreal' in perde
        assert 'não conseguirá' in html and 'entrar no sistema' in html
        assert 'Desativar Paula Souza em todas as imobiliárias' in html
        # Revogação local oferecida como ação distinta, por imobiliária.
        assert reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]) in html
        cenario['alvo'].refresh_from_db()
        assert cenario['alvo'].is_active is True
        assert not LogAuditoria.objects.filter(acao='USUARIO_DESATIVADO').exists()

    def test_lista_de_prevista_bate_com_o_post(self, client, cenario):
        """As imobiliárias listadas são exatamente as que deixam de valer."""
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:desativar_usuario', args=[cenario['alvo'].pk]))
        assert [a.pk for a in r.context['acessos']] == sorted(
            [cenario['ac_a'].pk, cenario['ac_b'].pk],
            key=lambda pk: AcessoUsuario.objects.get(pk=pk).imobiliaria.nome)
        client.post(reverse('core:desativar_usuario', args=[cenario['alvo'].pk]))
        cenario['alvo'].refresh_from_db()
        assert cenario['alvo'].is_active is False
        # Vínculos preservados (voltam a valer na reativação), como a tela informa.
        assert AcessoUsuario.objects.filter(usuario=cenario['alvo'], ativo=True).count() == 2

    def test_ultimo_admin_bloqueia_na_confirmacao(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:desativar_usuario', args=[cenario['gestor'].pk]))
        html = r.content.decode()
        assert 'Desativação bloqueada' in html and 'último administrador' in html
        assert 'Imobiliária Aurora' in html
        assert 'em todas as imobiliárias</button>' not in html

    def test_propria_conta_bloqueia(self, client):
        staff = UserFactory(is_staff=True, is_superuser=True)
        client.force_login(staff)
        r = client.get(reverse('core:desativar_usuario', args=[staff.pk]))
        assert 'não pode desativar a própria conta' in r.content.decode()
        # nenhum formulário de desativação (o "Sair" do menu não conta)
        html = r.content.decode()
        assert html.count('<form method="post"') == html.count('class="form-sair"')

    def test_admin_local_get_403(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:desativar_usuario', args=[cenario['alvo'].pk]))
        assert r.status_code == 403
        assert LogAuditoria.objects.filter(acao='ACESSO_NEGADO_ESCOPO').exists()

    def test_usuario_ja_desativado_redireciona(self, client, cenario):
        cenario['alvo'].is_active = False
        cenario['alvo'].save()
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:desativar_usuario', args=[cenario['alvo'].pk]))
        assert r.status_code == 302


class TestConfirmacaoRevogar:
    def test_mostra_perde_e_preserva(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]))
        html = r.content.decode()
        assert 'Contabilidade Alfa' in html
        assert 'Imobiliária Aurora' in _secao(html, 'perde-acesso')
        assert 'Imobiliária Boreal' not in _secao(html, 'perde-acesso')
        assert 'Imobiliária Boreal' in _secao(html, 'preserva-acesso')
        assert 'Continua com acesso a' in html and 'a conta continua ativa' in html
        assert 'Revogar acesso a Imobiliária Aurora' in html

    def test_post_faz_o_que_a_previa_mostrou(self, client, cenario):
        client.force_login(cenario['gestor'])
        client.get(reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]))
        assert not LogAuditoria.objects.filter(acao='ACESSO_REVOGADO').exists()
        client.post(reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]))
        for k in ('ac_a', 'ac_b', 'alvo'):
            cenario[k].refresh_from_db()
        assert cenario['ac_a'].ativo is False
        assert cenario['ac_b'].ativo is True and cenario['alvo'].is_active is True

    def test_admin_local_nao_ve_desativacao_global(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]))
        html = r.content.decode()
        assert reverse('core:desativar_usuario', args=[cenario['alvo'].pk]) not in html
        # B está fora do escopo deste gestor: não é exibida, e a tela avisa.
        assert 'Imobiliária Boreal' not in html
        assert 'fora do seu escopo' in html
        assert 'Revogar acesso a Imobiliária Aurora' in html

    def test_admin_global_ve_desativacao_como_acao_separada(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:excluir_acesso', args=[cenario['ac_a'].pk]))
        html = r.content.decode()
        assert reverse('core:desativar_usuario', args=[cenario['alvo'].pk]) in html
        assert 'Ver alcance da desativação do usuário' in html


class TestListaUsuarios:
    def test_lista_mostra_imobiliarias_e_acoes_distintas(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        r = client.get(reverse('core:listar_usuarios'))
        html = r.content.decode()
        assert 'Imobiliária Aurora, Imobiliária Boreal' in ' '.join(html.split())
        assert f'{reverse("core:listar_acessos")}?usuario={cenario["alvo"].pk}' in html
        assert 'Desativar usuário' in html
        assert "confirm('Desativar" not in html

    def test_admin_local_so_ve_vinculos_do_escopo(self, client, cenario):
        client.force_login(cenario['gestor'])
        r = client.get(reverse('core:listar_usuarios'))
        alvo = next(u for u in r.context['usuarios'] if u.pk == cenario['alvo'].pk)
        assert [a.imobiliaria.nome for a in alvo.acessos_no_escopo] == ['Imobiliária Aurora']
