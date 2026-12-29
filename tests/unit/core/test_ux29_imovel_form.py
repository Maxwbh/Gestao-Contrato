"""UX29: cadastro de imóvel — rótulos curtos, exemplos no placeholder, regras no ⓘ."""
import pytest
from django.urls import reverse

from core.forms import ImovelForm
from core.models import Imovel


def test_placeholders_com_exemplo():
    form = ImovelForm()
    attrs = {n: form.fields[n].widget.attrs.get('placeholder') for n in
             ('identificacao', 'quadra', 'lote', 'complemento_lote', 'complemento', 'valor', 'area')}
    assert attrs['identificacao'] == 'Ex.: Quadra A – Lote 13'
    assert attrs['quadra'] == 'Ex.: 03-B'
    assert attrs['lote'] == 'Ex.: 12-A'
    assert attrs['complemento_lote'] == 'Ex.: parte A'
    assert attrs['complemento'] == 'Ex.: Casa 2'
    assert attrs['valor'] == '0,00'  # o "R$" é o prefixo do campo


def test_rotulos_e_unidades():
    form = ImovelForm()
    assert form.fields['area'].label == 'Área'
    assert form.fields['valor'].label == 'Valor'
    # máscara sem "R$" dentro do valor: o prefixo já mostra a moeda
    assert form.fields['valor'].widget.attrs['data-mask'] == 'decimal'
    assert Imovel._meta.get_field('disponivel').verbose_name == 'Disponível para venda'
    assert form.fields['imobiliaria'].empty_label == 'Selecione'
    assert form.fields['estado'].choices[0] == ('', 'Selecione')


def test_ajudas_so_com_regra():
    """help_text que só repetia exemplo saiu (virou placeholder); os ⓘ explicam regra."""
    campo = Imovel._meta.get_field
    for nome in ('quadra', 'lote', 'loteamento', 'latitude', 'longitude'):
        assert not campo(nome).help_text, nome
    assert 'Quadra A — Lote 13' in campo('identificacao').help_text
    assert 'Lote 09-A' in campo('complemento_lote').help_text
    assert 'Não entra na identificação do lote' in campo('complemento').help_text
    assert 'IPTU' in campo('inscricao_municipal').help_text
    assert 'novos contratos' in campo('disponivel').help_text


@pytest.fixture
def html(client, django_user_model):
    u = django_user_model.objects.create_superuser(
        username='admin-ficticio', email='admin@exemplo.invalid', password='x')
    client.force_login(u)
    resp = client.get(reverse('core:criar_imovel'))
    assert resp.status_code == 200
    return resp.content.decode()


@pytest.mark.django_db
def test_tela_sem_card_de_dicas_e_com_acentos(html):
    assert 'Dicas de Preenchimento' not in html
    assert 'CEP preenche automaticamente' not in html
    for sem_acento in ('Informacoes Basicas', 'Geolocalizacao', 'Usar Endereco do Formulario',
                       'Preencher Endereco', 'Documentacao', 'Observacoes', 'botao direito'):
        assert sem_acento not in html, sem_acento
    assert 'Informações básicas' in html and 'Localização no mapa' in html
    assert 'm²' in html and '>m2<' not in html
    # ⓘ do mapa e de colar coordenadas
    for rotulo in ('Do endereço para o mapa', 'Do mapa para o endereço', 'Colar coordenadas'):
        assert f'aria-label="Ajuda: {rotulo}"' in html


@pytest.mark.django_db
def test_nominatim_envia_so_a_origem(html):
    """O Nominatim (OSM) bloqueia pedidos sem Referer; o site usa same-origin."""
    assert "referrerPolicy: 'strict-origin-when-cross-origin'" in html
    assert html.count('NOMINATIM_OPCOES)') == 2
    # GPS volta ao rótulo original e não abre alerta de sucesso
    assert 'Localização obtida com sucesso' not in html
    assert "</i> GPS'" not in html
