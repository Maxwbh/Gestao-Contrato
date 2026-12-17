"""
Isolamento entre imobiliárias no app contratos (revisão das HUs).

- HU-14: pagamento/geração de boleto de intermediária — intermediária de
  outra imobiliária é negada (403) e conta_bancaria_id de outra imobiliária
  dá 404 (sem criar parcela).
- HU-01: assistente de contrato lista só imobiliárias/imóveis do usuário.
"""
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse

from contratos.forms import ContratoWizardBasicoForm
from contratos.models import PrestacaoIntermediaria
from core.hashids_utils import encode_id
from financeiro.models import Parcela
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ImovelFactory,
    SuperUserFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    user = UserFactory(is_staff=False, is_superuser=False)
    acesso = AcessoUsuarioFactory(usuario=user)
    imob_a = acesso.imobiliaria
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a))
    contrato_b = ContratoFactory()
    imob_b = contrato_b.imobiliaria
    inter_a = PrestacaoIntermediaria.objects.create(
        contrato=contrato_a, numero_sequencial=1, mes_vencimento=6, valor=Decimal('5000'),
    )
    inter_b = PrestacaoIntermediaria.objects.create(
        contrato=contrato_b, numero_sequencial=1, mes_vencimento=6, valor=Decimal('5000'),
    )
    return {
        'user': user,
        'imob_a': imob_a,
        'imob_b': imob_b,
        'contrato_a': contrato_a,
        'contrato_b': contrato_b,
        'inter_a': inter_a,
        'inter_b': inter_b,
        'conta_a': ContaBancariaFactory(imobiliaria=imob_a),
        'conta_b': ContaBancariaFactory(imobiliaria=imob_b),
    }


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


# =============================================================================
# HU-14 — intermediárias
# =============================================================================

@pytest.mark.django_db
class TestIntermediariaIsolamento:

    def test_gerar_boleto_com_conta_de_outra_imobiliaria_404_sem_criar_parcela(self, client_a, cenario):
        inter = cenario['inter_a']
        antes = Parcela.objects.filter(contrato=cenario['contrato_a']).count()
        url = reverse('contratos:intermediarias_gerar_boleto', kwargs={'hid': encode_id(inter.pk)})
        with patch('financeiro.models.Parcela.gerar_boleto') as gerar:
            resp = client_a.post(url, {'conta_bancaria_id': cenario['conta_b'].pk, 'force': 'true'})
        assert resp.status_code == 404
        gerar.assert_not_called()
        assert Parcela.objects.filter(contrato=cenario['contrato_a']).count() == antes
        inter.refresh_from_db()
        assert inter.parcela_vinculada_id is None

    def test_gerar_boleto_com_conta_da_propria_imobiliaria(self, client_a, cenario):
        inter = cenario['inter_a']
        url = reverse('contratos:intermediarias_gerar_boleto', kwargs={'hid': encode_id(inter.pk)})
        with patch('financeiro.models.Parcela.gerar_boleto',
                   return_value={'sucesso': True, 'nosso_numero': '1'}) as gerar:
            resp = client_a.post(url, {'conta_bancaria_id': cenario['conta_a'].pk, 'force': 'true'})
        assert resp.status_code == 200
        assert gerar.call_args[0][0].pk == cenario['conta_a'].pk

    def test_gerar_boleto_de_intermediaria_de_outra_imobiliaria_negado(self, client_a, cenario):
        inter = cenario['inter_b']
        url = reverse('contratos:intermediarias_gerar_boleto', kwargs={'hid': encode_id(inter.pk)})
        resp = client_a.post(url, {'force': 'true'})
        assert resp.status_code == 403
        inter.refresh_from_db()
        assert inter.parcela_vinculada_id is None

    def test_pagar_intermediaria_de_outra_imobiliaria_negado(self, client_a, cenario):
        inter = cenario['inter_b']
        url = reverse('contratos:intermediarias_pagar', kwargs={'hid': encode_id(inter.pk)})
        resp = client_a.post(url, {'valor_pago': '5000'})
        assert resp.status_code == 403
        inter.refresh_from_db()
        assert inter.paga is False

    def test_atualizar_e_excluir_intermediaria_de_outra_imobiliaria_negado(self, client_a, cenario):
        inter = cenario['inter_b']
        hid = encode_id(inter.pk)
        resp = client_a.post(reverse('contratos:intermediarias_atualizar', kwargs={'hid': hid}),
                             {'valor': '1'})
        assert resp.status_code == 403
        resp = client_a.post(reverse('contratos:intermediarias_excluir', kwargs={'hid': hid}))
        assert resp.status_code == 403
        inter.refresh_from_db()
        assert inter.valor == Decimal('5000')

    def test_criar_intermediaria_em_contrato_de_outra_imobiliaria_negado(self, client_a, cenario):
        url = reverse('contratos:intermediarias_criar',
                      kwargs={'contrato_hid': encode_id(cenario['contrato_b'].pk)})
        resp = client_a.post(url, {'mes_vencimento': '12', 'valor': '1000'})
        assert resp.status_code == 403
        assert cenario['contrato_b'].intermediarias.count() == 1

    def test_pagar_intermediaria_do_proprio_escopo(self, client_a, cenario):
        inter = cenario['inter_a']
        url = reverse('contratos:intermediarias_pagar', kwargs={'hid': encode_id(inter.pk)})
        resp = client_a.post(url, {'valor_pago': '5000', 'forma_pagamento': 'PIX'})
        assert resp.status_code == 200
        inter.refresh_from_db()
        assert inter.paga is True


# =============================================================================
# HU-01 — assistente de contrato
# =============================================================================

@pytest.mark.django_db
class TestWizardIsolamento:

    def test_form_lista_apenas_imobiliarias_e_imoveis_do_usuario(self, cenario):
        imovel_a = ImovelFactory(imobiliaria=cenario['imob_a'])
        imovel_b = ImovelFactory(imobiliaria=cenario['imob_b'])
        form = ContratoWizardBasicoForm(user=cenario['user'])
        imobs = set(form.fields['imobiliaria'].queryset.values_list('pk', flat=True))
        imoveis = set(form.fields['imovel'].queryset.values_list('pk', flat=True))
        assert imobs == {cenario['imob_a'].pk}
        assert imovel_a.pk in imoveis
        assert imovel_b.pk not in imoveis

    def test_form_recusa_imobiliaria_e_imovel_de_outro_escopo(self, cenario):
        imovel_b = ImovelFactory(imobiliaria=cenario['imob_b'])
        form = ContratoWizardBasicoForm(data={
            'imobiliaria': cenario['imob_b'].pk,
            'imovel': imovel_b.pk,
            'comprador': CompradorFactory().pk,
        }, user=cenario['user'])
        assert not form.is_valid()
        assert 'imobiliaria' in form.errors
        assert 'imovel' in form.errors

    def test_superuser_continua_vendo_todas(self, cenario):
        form = ContratoWizardBasicoForm(user=SuperUserFactory())
        imobs = set(form.fields['imobiliaria'].queryset.values_list('pk', flat=True))
        assert {cenario['imob_a'].pk, cenario['imob_b'].pk} <= imobs

    def test_view_do_wizard_usa_escopo_do_usuario(self, client_a, cenario):
        resp = client_a.get(reverse('contratos:wizard', kwargs={'step': 'basico'}))
        assert resp.status_code == 200
        imobs = set(resp.context['form'].fields['imobiliaria'].queryset.values_list('pk', flat=True))
        assert imobs == {cenario['imob_a'].pk}

    def test_api_imoveis_do_wizard_nao_lista_outra_imobiliaria(self, client_a, cenario):
        ImovelFactory(imobiliaria=cenario['imob_b'])
        resp = client_a.get(reverse('contratos:wizard_imoveis'),
                            {'imobiliaria_id': cenario['imob_b'].pk})
        assert resp.status_code == 200
        assert resp.json()['imoveis'] == []

    def test_api_imoveis_do_wizard_lista_a_propria_imobiliaria(self, client_a, cenario):
        imovel_a = ImovelFactory(imobiliaria=cenario['imob_a'])
        resp = client_a.get(reverse('contratos:wizard_imoveis'),
                            {'imobiliaria_id': cenario['imob_a'].pk})
        assert imovel_a.pk in [i['id'] for i in resp.json()['imoveis']]
