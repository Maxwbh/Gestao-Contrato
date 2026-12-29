"""UX32 — parcelas adicionais (intermediárias): periodicidade, textos e scripts da lista."""
from pathlib import Path

import pytest
from django.urls import reverse

from contratos.forms import IntermediariaPadraoForm
from contratos.views import ContratoWizardView
from core.hashids_utils import encode_id

RAIZ = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente_admin(client, django_user_model):
    usuario = django_user_model.objects.create_superuser(
        username='admin-ux32', email='admin-ux32@exemplo.com', password='senha-ficticia-1')
    client.force_login(usuario)
    return client


def test_lista_roda_script_depois_do_bootstrap(cliente_admin, contrato_factory):
    """O script da lista ficava no bloco de conteúdo e rodava antes de o
    base.html definir window.bootstrap: 'bootstrap is not defined' e nenhum
    botão funcionava."""
    contrato = contrato_factory()
    url = reverse('contratos:intermediarias_listar', args=[encode_id(contrato.pk)])
    html = cliente_admin.get(url).content.decode()
    assert html.index('window.bootstrap = {') < html.index('new bootstrap.Modal')
    assert 'id="interTipo"' in html and 'value="outro"' in html  # periodicidade em lista
    assert 'Nº do mês do contrato, de 1 a' in html
    assert 'Valor Original' not in html and 'Confirmar Pagamento' not in html


def test_rotulos_do_formulario_iguais_aos_da_tela():
    f = IntermediariaPadraoForm()
    assert f.fields['valor'].label == 'Valor de cada reforço'
    assert f.fields['mes_inicio'].label == 'Mês do 1º reforço'
    assert f.fields['intervalo_meses'].label == 'A cada (meses)'
    assert f.fields['numero_ocorrencias'].label == 'Quantidade de reforços'
    for campo in f.fields.values():
        assert 'title' not in campo.widget.attrs


@pytest.mark.parametrize('padrao, esperado', [
    ({'numero_ocorrencias': 1, 'intervalo_meses': 12}, 'unico'),
    ({'numero_ocorrencias': 3, 'intervalo_meses': 6}, 'semestral'),
    ({'numero_ocorrencias': 3, 'intervalo_meses': 12}, 'anual'),
    ({'numero_ocorrencias': 3, 'intervalo_meses': 3}, 'outro'),
])
def test_tipo_reforco_reconhece_outro_intervalo(padrao, esperado):
    assert ContratoWizardView._tipo_reforco('padrao', padrao) == esperado


def test_texto_ajuda_mes_com_prazo():
    assert ContratoWizardView._texto_ajuda_mes({'numero_parcelas': 120}).startswith(
        'Nº do mês do contrato, de 1 a 120.')


def test_etapa3_periodicidade_em_lista_e_sem_erro_antecipado():
    html = (RAIZ / 'templates/contratos/wizard/step3_intermediarias.html').read_text(encoding='utf-8')
    assert '<select class="form-select" id="tipo_reforco_ui"' in html
    assert 'function faltaPreencher' in html
    assert 'Seq. *' not in html


def test_ia_tokens_numeros_sem_virgula_no_javascript():
    html = (RAIZ / 'templates/core/ia_tokens_config.html').read_text(encoding='utf-8')
    assert '{{ m.preco_in }}' not in html and '{{ m.preco_out }}' not in html
