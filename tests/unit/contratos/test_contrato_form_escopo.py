"""
HU-01 / HU-05 — Formulário "Novo Contrato" (simples) e lista de reajustes
respeitam o escopo de imobiliárias do usuário (isolamento multi-tenant).
"""
import pytest
from django.urls import reverse

from contratos.forms import ContratoForm
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContaBancariaFactory, ImobiliariaFactory, ImovelFactory,
    ReajusteFactory, ContratoFactory, SuperUserFactory,
)


@pytest.fixture
def cenario(db):
    acesso = AcessoUsuarioFactory()
    imob_outra = ImobiliariaFactory()
    return {
        'usuario': acesso.usuario,
        'imob_minha': acesso.imobiliaria,
        'imob_outra': imob_outra,
        'imovel_meu': ImovelFactory(imobiliaria=acesso.imobiliaria, disponivel=True),
        'imovel_alheio': ImovelFactory(imobiliaria=imob_outra, disponivel=True),
        'conta_minha': ContaBancariaFactory(imobiliaria=acesso.imobiliaria),
        'conta_alheia': ContaBancariaFactory(imobiliaria=imob_outra),
    }


@pytest.mark.django_db
class TestContratoFormEscopo:
    def test_campos_so_oferecem_dados_do_usuario(self, cenario):
        form = ContratoForm(user=cenario['usuario'])
        assert list(form.fields['imobiliaria'].queryset) == [cenario['imob_minha']]
        assert list(form.fields['imovel'].queryset) == [cenario['imovel_meu']]
        assert list(form.fields['conta_bancaria_padrao'].queryset) == [cenario['conta_minha']]

    def test_valores_de_outra_imobiliaria_viram_erro_de_campo(self, cenario):
        form = ContratoForm(user=cenario['usuario'], data={
            'imobiliaria': cenario['imob_outra'].pk,
            'imovel': cenario['imovel_alheio'].pk,
            'conta_bancaria_padrao': cenario['conta_alheia'].pk,
        })
        assert not form.is_valid()
        for campo in ('imobiliaria', 'imovel', 'conta_bancaria_padrao'):
            assert campo in form.errors

    def test_view_novo_contrato_passa_o_usuario(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('contratos:criar'))
        assert resp.status_code == 200
        form = resp.context['form']
        assert cenario['imob_outra'] not in list(form.fields['imobiliaria'].queryset)
        assert cenario['imovel_alheio'] not in list(form.fields['imovel'].queryset)
        assert cenario['conta_alheia'] not in list(form.fields['conta_bancaria_padrao'].queryset)

    def test_superuser_ve_todas(self, client, cenario):
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('contratos:criar'))
        imobs = list(resp.context['form'].fields['imobiliaria'].queryset)
        assert cenario['imob_minha'] in imobs and cenario['imob_outra'] in imobs


@pytest.mark.django_db
class TestListarReajustesEscopo:
    def test_lista_so_reajustes_das_imobiliarias_do_usuario(self, client, cenario):
        meu = ReajusteFactory(contrato=ContratoFactory(imovel=cenario['imovel_meu']))
        ReajusteFactory(contrato=ContratoFactory(imovel=cenario['imovel_alheio']))
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('financeiro:listar_reajustes'))
        assert resp.status_code == 200
        assert list(resp.context['reajustes']) == [meu]

    def test_superuser_ve_todos(self, client, cenario):
        ReajusteFactory(contrato=ContratoFactory(imovel=cenario['imovel_meu']))
        ReajusteFactory(contrato=ContratoFactory(imovel=cenario['imovel_alheio']))
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('financeiro:listar_reajustes'))
        assert len(resp.context['reajustes']) == 2
