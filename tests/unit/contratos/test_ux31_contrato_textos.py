"""UX31 — cadastro e assistente de contrato: rótulos curtos, ⓘ, acentos e formatos BR."""
from datetime import date

import pytest
from django.urls import reverse

from contratos.forms import ContratoForm, ContratoWizardBasicoForm
from core.templatetags.format_filters import data_br

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente_admin(client, django_user_model):
    usuario = django_user_model.objects.create_superuser(
        username='admin-ux31', email='admin-ux31@exemplo.com', password='senha-ficticia-1')
    client.force_login(usuario)
    return client


def test_cadastro_com_acentos_e_selecione(cliente_admin):
    html = cliente_admin.get(reverse('contratos:criar')).content.decode()
    for texto in ('Campos obrigatórios', 'Partes do contrato', 'Correção monetária e reajuste',
                  'Cláusulas de rescisão e cessão', 'Parcelas intermediárias', 'Observações',
                  'Selecione', 'Conta principal da imobiliária'):
        assert texto in html, texto
    for texto in ('obrigatorios', 'Configuracao de', 'Correcao Monetaria', 'Clausulas',
                  'Intermediarias', 'Observacoes', '---------'):
        assert texto not in html, texto


def test_assistente_tem_ajuda_nos_campos(cliente_admin):
    html = cliente_admin.get(reverse('contratos:wizard')).content.decode()
    for campo in ('numero_contrato', 'valor_entrada', 'numero_parcelas', 'dia_vencimento',
                  'tipo_amortizacao', 'tipo_correcao', 'reajuste_teto'):
        assert f'id="id_{campo}_ajuda"' in html, campo
    assert 'campo-obrigatorio' in html
    assert '---------' not in html
    # Price × SAC: a explicação está no ⓘ, não num painel fixo
    assert 'amort_price_info' not in html


def test_rotulos_iguais_no_cadastro_e_no_assistente():
    cadastro, assistente = ContratoForm(), ContratoWizardBasicoForm()
    for campo in ('numero_parcelas', 'dia_vencimento', 'tipo_amortizacao',
                  'data_primeiro_vencimento', 'tipo_correcao_fallback'):
        assert cadastro.fields[campo].label == assistente.fields[campo].label, campo
    assert cadastro.fields['tipo_correcao_fallback'].label == 'Índice substituto'
    assert cadastro.fields['tipo_correcao_fallback'].choices[0] == ('', 'Nenhum')
    assert 'Opcional.' not in cadastro.fields['valor_entrada'].help_text


@pytest.mark.parametrize('valor, esperado', [
    ('2026-12-29', '29/12/2026'),
    (date(2027, 2, 10), '10/02/2027'),
    ('', ''),
    ('texto', 'texto'),
])
def test_filtro_data_br(valor, esperado):
    assert data_br(valor) == esperado
