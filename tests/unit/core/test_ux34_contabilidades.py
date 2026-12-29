"""UX34 — contabilidades: rótulos, ⓘ, acentos e correções da lista e das configurações."""
from pathlib import Path

import pytest
from django.urls import reverse

from core.forms import ContabilidadeForm

RAIZ = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente_admin(client, django_user_model):
    usuario = django_user_model.objects.create_superuser(
        username='admin-ux34', email='admin-ux34@exemplo.com', password='senha-ficticia-1')
    client.force_login(usuario)
    return client


def test_rotulos_e_ajudas_do_formulario():
    f = ContabilidadeForm()
    assert f.fields['nome'].label == 'Nome'
    assert f.fields['razao_social'].label == 'Razão social'
    assert f.fields['endereco'].label == 'Endereço'
    assert f.fields['cnpj'].help_text == 'Aceita também o CNPJ alfanumérico.'
    assert f.fields['email'].widget.attrs['placeholder'].startswith('Ex.:')


def test_cadastro_com_acentos_e_ajuda(cliente_admin, contabilidade_factory):
    c = contabilidade_factory()
    html = cliente_admin.get(reverse('core:editar_contabilidade', args=[c.pk])).content.decode()
    for texto in ('Dados da contabilidade', 'Contato e endereço', 'Imobiliárias vinculadas',
                  'Salvar contabilidade', 'id_cnpj_ajuda'):
        assert texto in html
    for antigo in ('Informacoes', 'Razao Social', 'Endereco Completo', 'Nenhuma imobiliaria'):
        assert antigo not in html
    assert f'?contabilidade={c.pk}' in html


def test_lista_exclusao_por_data_attrs(cliente_admin, contabilidade_factory):
    contabilidade_factory(nome="Contabilidade D'Exemplo", cnpj=None)
    html = cliente_admin.get(reverse('core:listar_contabilidades')).content.decode()
    # nome com apóstrofo quebrava o onclick="confirmarExclusao('...')"
    assert 'onclick="confirmarExclusao(' not in html
    assert 'data-nome="Contabilidade D&#x27;Exemplo"' in html
    assert 'CNPJ:</strong> None' not in html
    assert 'Gerenciar Contabilidades' not in html


def test_nova_imobiliaria_vem_com_a_contabilidade(cliente_admin, contabilidade_factory):
    c = contabilidade_factory()
    url = reverse('core:criar_imobiliaria') + f'?contabilidade={c.pk}'
    form = cliente_admin.get(url).context['form']
    assert form.initial.get('contabilidade') == c.pk


def test_configuracoes_sem_bg_opacity(cliente_admin, contabilidade_factory):
    c = contabilidade_factory()
    html = cliente_admin.get(reverse('core:contabilidade_configuracoes', args=[c.pk])).content.decode()
    assert 'bg-opacity-10' not in html and 'kpi-icone' in html
    assert 'Salvar alterações' in html and 'preparado para 2026' not in html


def test_toggle_pf_pj_so_em_tela_com_tipo_pessoa():
    js = (RAIZ / 'static/js/custom.js').read_text(encoding='utf-8')
    assert "if (!tipoPessoaSelect && !tipoPessoaRadios.length) return;" in js
