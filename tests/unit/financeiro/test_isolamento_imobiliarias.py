"""
Isolamento entre imobiliárias no app financeiro (revisão das HUs).

- HU-03: conta_bancaria_id do POST na geração de boleto precisa ser da
  imobiliária do contrato.
- HU-07: carnê de múltiplos contratos só considera contratos do escopo.
- HU-05: grade de reajustes pendentes e aplicação em lote restritas ao escopo.
- HU-18: filtros dos relatórios restritos ao escopo; `dias` inválido não gera 500.
"""
import json
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse

from core.hashids_utils import encode_id
from financeiro.models import Reajuste
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ImovelFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    """Usuário com acesso à imobiliária A; a imobiliária B é de outro tenant."""
    user = UserFactory(is_staff=False, is_superuser=False)
    acesso = AcessoUsuarioFactory(usuario=user)
    imob_a = acesso.imobiliaria
    contrato_a = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a))
    contrato_b = ContratoFactory()
    imob_b = contrato_b.imobiliaria
    assert imob_a.pk != imob_b.pk
    return {
        'user': user,
        'imob_a': imob_a,
        'imob_b': imob_b,
        'contrato_a': contrato_a,
        'contrato_b': contrato_b,
        'conta_a': ContaBancariaFactory(imobiliaria=imob_a),
        'conta_b': ContaBancariaFactory(imobiliaria=imob_b),
    }


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


# =============================================================================
# HU-03 — conta bancária na geração de boleto
# =============================================================================

@pytest.mark.django_db
class TestContaBancariaGeracaoBoleto:

    def test_gerar_boleto_parcela_com_conta_de_outra_imobiliaria_404(self, client_a, cenario):
        parcela = cenario['contrato_a'].parcelas.order_by('numero_parcela').first()
        url = reverse('financeiro:gerar_boleto', kwargs={'hid': encode_id(parcela.pk)})
        with patch('financeiro.models.Parcela.gerar_boleto') as gerar:
            resp = client_a.post(url, {
                'conta_bancaria_id': cenario['conta_b'].pk, 'force': 'true',
            })
        assert resp.status_code == 404
        gerar.assert_not_called()

    def test_gerar_boleto_parcela_com_conta_da_propria_imobiliaria(self, client_a, cenario):
        parcela = cenario['contrato_a'].parcelas.order_by('numero_parcela').first()
        url = reverse('financeiro:gerar_boleto', kwargs={'hid': encode_id(parcela.pk)})
        with patch('financeiro.models.Parcela.gerar_boleto',
                   return_value={'sucesso': False, 'erro': 'x'}) as gerar:
            resp = client_a.post(url, {
                'conta_bancaria_id': cenario['conta_a'].pk, 'force': 'true',
            })
        assert resp.status_code == 400
        gerar.assert_called_once()
        assert gerar.call_args[0][0].pk == cenario['conta_a'].pk

    def test_api_boleto_gerar_com_conta_de_outra_imobiliaria_404(self, client_a, cenario):
        parcela = cenario['contrato_a'].parcelas.order_by('numero_parcela').first()
        url = reverse('financeiro:api_boleto_gerar', kwargs={'parcela_id': parcela.pk})
        with patch('financeiro.models.Parcela.gerar_boleto') as gerar:
            resp = client_a.post(
                url, json.dumps({'conta_bancaria_id': cenario['conta_b'].pk, 'force': True}),
                content_type='application/json',
            )
        assert resp.status_code == 404
        gerar.assert_not_called()

    def test_gerar_boletos_contrato_com_conta_de_outra_imobiliaria_404(self, client_a, cenario):
        url = reverse('financeiro:gerar_boletos_contrato',
                      kwargs={'contrato_id': cenario['contrato_a'].pk})
        with patch('financeiro.models.Parcela.gerar_boleto') as gerar:
            resp = client_a.post(url, {
                'conta_bancaria_id': cenario['conta_b'].pk, 'force': 'true',
            })
        assert resp.status_code == 404
        gerar.assert_not_called()


# =============================================================================
# HU-07 — carnê de múltiplos contratos
# =============================================================================

@pytest.mark.django_db
class TestCarneMultiplosIsolamento:

    def _payload(self, contrato):
        pids = list(contrato.parcelas.values_list('pk', flat=True)[:2])
        return {'contrato_id': contrato.pk, 'parcela_ids': pids}

    def test_contrato_de_outra_imobiliaria_e_ignorado(self, client_a, cenario):
        url = reverse('financeiro:download_carne_multiplos')
        body = {'contratos': [self._payload(cenario['contrato_b'])]}
        with patch('financeiro.services.carne_service.gerar_carne_multiplos_contratos',
                   return_value=b'%PDF') as gerar:
            resp = client_a.post(url, json.dumps(body), content_type='application/json')
        assert resp.status_code == 400
        gerar.assert_not_called()

    def test_mistura_gera_apenas_contratos_do_escopo(self, client_a, cenario):
        url = reverse('financeiro:download_carne_multiplos')
        body = {'contratos': [
            self._payload(cenario['contrato_a']),
            self._payload(cenario['contrato_b']),
        ]}
        with patch('financeiro.services.carne_service.gerar_carne_multiplos_contratos',
                   return_value=b'%PDF') as gerar:
            resp = client_a.post(url, json.dumps(body), content_type='application/json')
        assert resp.status_code == 200
        enviados = gerar.call_args[0][0]
        assert [c['contrato'].pk for c in enviados] == [cenario['contrato_a'].pk]


# =============================================================================
# HU-05 — reajustes pendentes e aplicação em lote
# =============================================================================

@pytest.mark.django_db
class TestReajustesPendentesIsolamento:

    def test_grade_lista_apenas_contratos_do_escopo(self, client_a, cenario):
        with patch('financeiro.views.Reajuste.calcular_ciclo_pendente', return_value=2):
            resp = client_a.get(reverse('financeiro:reajustes_pendentes'))
        assert resp.status_code == 200
        ids = {
            item['contrato'].pk
            for grupo in resp.context['pendentes_agrupados']
            for item in grupo['contratos']
        }
        assert cenario['contrato_a'].pk in ids
        assert cenario['contrato_b'].pk not in ids

    def test_lote_calculado_recusa_contrato_de_outra_imobiliaria(self, client_a, cenario):
        url = reverse('financeiro:aplicar_reajuste_lote')
        with patch('financeiro.views.Reajuste.calcular_ciclo_pendente', return_value=2) as ciclo, \
                patch('financeiro.views.Reajuste.preview_reajuste',
                      return_value={'erro': 'sem índice'}):
            resp = client_a.post(
                url, json.dumps({'contrato_ids': [cenario['contrato_b'].pk]}),
                content_type='application/json',
            )
        assert resp.status_code == 200
        res = resp.json()['resultados'][0]
        assert res['sucesso'] is False
        assert res['erro'] == 'Contrato não encontrado'
        ciclo.assert_not_called()
        assert not Reajuste.objects.filter(contrato=cenario['contrato_b']).exists()

    def test_lote_informado_recusa_contrato_de_outra_imobiliaria(self, client_a, cenario):
        url = reverse('financeiro:aplicar_reajuste_informado_lote')
        with patch('financeiro.views.Reajuste.calcular_ciclo_pendente', return_value=2):
            resp = client_a.post(
                url,
                json.dumps({
                    'contrato_ids': [cenario['contrato_a'].pk, cenario['contrato_b'].pk],
                    'percentual_informado': '5',
                }),
                content_type='application/json',
            )
        assert resp.status_code == 200
        por_id = {r['contrato_id']: r for r in resp.json()['resultados']}
        assert por_id[cenario['contrato_b'].pk]['erro'] == 'Contrato não encontrado'
        assert not Reajuste.objects.filter(contrato=cenario['contrato_b']).exists()
        # o contrato do próprio escopo continua sendo processado
        assert Reajuste.objects.filter(
            contrato=cenario['contrato_a'], percentual_bruto=Decimal('5'),
        ).exists()


# =============================================================================
# HU-18 — filtros dos relatórios
# =============================================================================

@pytest.mark.django_db
class TestRelatoriosFiltrosIsolamento:

    @pytest.mark.parametrize('url_name', [
        'financeiro:relatorio_prestacoes_a_pagar',
        'financeiro:relatorio_prestacoes_pagas',
        'financeiro:relatorio_posicao_contratos',
        'financeiro:relatorio_previsao_reajustes',
    ])
    def test_lista_de_imobiliarias_restrita_ao_escopo(self, client_a, cenario, url_name):
        resp = client_a.get(reverse(url_name))
        assert resp.status_code == 200
        imobs = set(resp.context['imobiliarias'].values_list('pk', flat=True))
        assert imobs == {cenario['imob_a'].pk}

    @pytest.mark.parametrize('url_name', [
        'financeiro:relatorio_prestacoes_a_pagar',
        'financeiro:relatorio_prestacoes_pagas',
    ])
    def test_lista_de_contratos_restrita_ao_escopo(self, client_a, cenario, url_name):
        resp = client_a.get(reverse(url_name))
        assert resp.status_code == 200
        contratos = set(resp.context['contratos'].values_list('pk', flat=True))
        assert cenario['contrato_a'].pk in contratos
        assert cenario['contrato_b'].pk not in contratos

    @pytest.mark.parametrize('valor, esperado', [
        ('abc', 60), ('', 60), ('-5', 1), ('999999999', 3650), ('90', 90),
    ])
    def test_previsao_reajustes_dias_invalido_usa_padrao(self, client_a, valor, esperado):
        resp = client_a.get(reverse('financeiro:relatorio_previsao_reajustes'), {'dias': valor})
        assert resp.status_code == 200
        assert resp.context['filtros']['dias'] == esperado

    def test_filtro_numerico_invalido_nao_gera_500(self, client_a):
        resp = client_a.get(
            reverse('financeiro:relatorio_prestacoes_a_pagar'),
            {'contrato': 'x', 'imobiliaria': 'y'},
        )
        assert resp.status_code == 200
