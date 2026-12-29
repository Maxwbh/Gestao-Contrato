"""UX33 — usuários e acessos: rótulos, confirmação do perfil de administrador e correções."""
from pathlib import Path

import pytest
from django.urls import reverse

from core.forms import AcessoUsuarioForm, NovoUsuarioForm
from core.models import AcessoUsuario, PerfilUsuario

RAIZ = Path(__file__).resolve().parents[3]


@pytest.fixture
def cenario(db):
    from tests.fixtures.factories import (AcessoUsuarioFactory, ContabilidadeFactory,
                                          ImobiliariaFactory, UserFactory)
    cont = ContabilidadeFactory()
    im = ImobiliariaFactory(contabilidade=cont)
    gestor = UserFactory()
    gestor.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    gestor.perfil.save()
    acesso = AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im)
    return gestor, im, acesso


def test_rotulos_do_novo_usuario(cenario):
    gestor, _, _ = cenario
    f = NovoUsuarioForm(cadastrador=gestor)
    assert f.fields['email'].label == 'E-mail de acesso'
    assert f.fields['email'].widget.attrs['placeholder'].startswith('Ex.:')


def test_erro_mantem_imobiliaria_e_permissoes_marcadas(cenario):
    gestor, im, _ = cenario
    f = NovoUsuarioForm({'first_name': 'Ana', 'last_name': 'Fictícia', 'email': 'ana@exemplo.com',
                         'senha1': 'x', 'senha2': 'y', f'imob_{im.id}': 'on', f'excl_{im.id}': 'on'},
                        cadastrador=gestor)
    assert not f.is_valid()
    linha = f.escopo[0][1][0]
    assert linha.marcada and linha.pode_excluir_marcado and not linha.pode_editar_marcado
    # sem envio, "Editar" já vem marcado
    assert NovoUsuarioForm(cadastrador=gestor).escopo[0][1][0].pode_editar_marcado


def test_tela_novo_usuario_pede_confirmacao_do_admin(client, cenario):
    gestor, _, _ = cenario
    client.force_login(gestor)
    html = client.get(reverse('core:criar_usuario')).content.decode()
    assert 'id="modalConfirmarAdmin"' in html and 'Conceder perfil de administrador?' in html
    assert 'Acessos autorizados' in html and 'E-mail de acesso' in html
    assert 'Novo Usuário do Sistema' not in html


def test_acesso_form_sem_form_aninhado_e_script_unico(client, cenario):
    gestor, _, acesso = cenario
    client.force_login(gestor)
    html = client.get(reverse('core:editar_acesso', args=[acesso.pk])).content.decode()
    # o Crispy abria um <form> dentro do <form> do template
    inicio = html.index('<form method="post" novalidate>')
    trecho = html[inicio:html.index('</form>', inicio)]
    assert '<form' not in trecho[1:]
    # extra_js aninhado no content saía duas vezes
    assert html.count("getElementById('id_contabilidade')") == 1
    assert 'Salvar acesso' in html and 'Dashboard' not in html


def test_acesso_form_rotulos(cenario):
    gestor, _, _ = cenario
    f = AcessoUsuarioForm(cadastrador=gestor)
    assert f.helper.form_tag is False
    assert f.fields['pode_editar'].label == 'Editar'
    assert f.fields['imobiliaria'].empty_label == 'Selecione'


def test_lista_de_acessos_escapa_nome(client, cenario):
    gestor, _, _ = cenario
    gestor.first_name = '<img src=x onerror=alert(1)>'
    gestor.save()
    client.force_login(gestor)
    html = client.get(reverse('core:listar_acessos')).content.decode()
    assert 'function esc(' in html and '${esc(nome)}' in html
    assert AcessoUsuario.objects.filter(usuario=gestor).exists()


def test_menu_acessos_autorizados():
    base = (RAIZ / 'templates/base.html').read_text(encoding='utf-8')
    assert 'Acessos de usuários' not in base and 'Acessos autorizados' in base
