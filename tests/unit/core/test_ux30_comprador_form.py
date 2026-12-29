"""UX30 — cadastro de compradores: textos, PF/PJ dinâmico e validação sem duplicar."""
import pytest
from django.urls import reverse

from core.forms import CompradorForm
from core.models import Comprador

pytestmark = pytest.mark.django_db


@pytest.fixture
def html(client, django_user_model):
    usuario = django_user_model.objects.create_superuser(
        username='admin-ux30', email='admin-ux30@exemplo.com', password='senha-ficticia-1')
    client.force_login(usuario)
    resposta = client.get(reverse('core:criar_comprador'))
    assert resposta.status_code == 200
    return resposta.content.decode()


def test_titulos_com_acento_e_sem_textos_redundantes(html):
    for texto in ('Campos obrigatórios', 'Os demais são opcionais', 'Tipo de cadastro',
                  'Dados pessoais', 'Endereço', 'Notificações', 'Cônjuge', 'Observações'):
        assert texto in html, texto
    for texto in ('obrigatorios', 'Identificacao', 'Endereco', 'Notificacoes',
                  'Observacoes', '(CEP preenche automaticamente)', '(se casado)',
                  'Só para pessoa física', 'Só para pessoa jurídica',
                  'Obrigatório para pessoa'):
        assert texto not in html, texto


def test_ajudas_e_selects(html):
    assert 'Aceita também o CNPJ alfanumérico.' in html
    assert 'ao sair do campo' in html  # ⓘ do CEP
    assert 'id="ajuda-notificacoes"' in html
    assert '---------' not in html  # UF e estado civil com "Selecione"


def test_help_texts_do_modelo_sem_regra_pf_pj():
    for campo in ('tipo_pessoa', 'nome', 'cpf', 'rg', 'data_nascimento', 'estado_civil',
                  'profissao', 'nome_fantasia', 'inscricao_estadual',
                  'inscricao_municipal', 'responsavel_legal', 'responsavel_cpf'):
        assert Comprador._meta.get_field(campo).help_text == '', campo
    assert Comprador._meta.get_field('cnpj').help_text == 'Aceita também o CNPJ alfanumérico.'


def test_rotulos_e_opcoes_do_formulario():
    form = CompradorForm()
    assert form.fields['nome'].label == 'Nome completo'
    assert form.fields['notificar_email'].label == 'E-mail'
    assert form.fields['estado'].choices[0] == ('', 'Selecione')
    assert form.fields['estado_civil'].choices[0] == ('', 'Selecione')


@pytest.mark.parametrize('tipo, campo', [('PF', 'cpf'), ('PJ', 'cnpj')])
def test_documento_obrigatorio_aparece_uma_vez(tipo, campo):
    form = CompradorForm(data={'tipo_pessoa': tipo, 'nome': 'Cadastro Ficticio',
                               'notificar_email': 'on'})
    assert not form.is_valid()
    assert len(form.errors[campo]) == 1
