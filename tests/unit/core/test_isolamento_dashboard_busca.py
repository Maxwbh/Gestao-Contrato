"""
Isolamento entre imobiliárias no painel geral (HU-18) e na busca global
Ctrl+K (HU-27). Staff/superuser continuam vendo tudo.
"""
from datetime import date, timedelta

import pytest
from django.core.cache import cache
from django.urls import reverse

from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    CompradorFactory,
    ContratoFactory,
    ImovelFactory,
    ParcelaFactory,
    UserFactory,
)


@pytest.fixture
def cenario(db):
    cache.clear()
    user = UserFactory(is_staff=False, is_superuser=False)
    imob_a = AcessoUsuarioFactory(usuario=user).imobiliaria
    contrato_a = ContratoFactory(
        numero_contrato='CTR-ISOLA-A',
        imovel=ImovelFactory(imobiliaria=imob_a, identificacao='Lote Isola A'),
        comprador=CompradorFactory(nome='Fulano Isola Alfa', email='alfa@isola.test'),
    )
    contrato_b = ContratoFactory(
        numero_contrato='CTR-ISOLA-B',
        imovel=ImovelFactory(identificacao='Lote Isola B'),
        comprador=CompradorFactory(nome='Fulano Isola Beta', email='beta@isola.test'),
    )
    ImovelFactory(imobiliaria=contrato_b.imobiliaria, identificacao='Lote Isola B2')
    vencida = date.today() - timedelta(days=5)
    ParcelaFactory(contrato=contrato_a, data_vencimento=vencida)
    ParcelaFactory(contrato=contrato_b, data_vencimento=vencida)
    return {'user': user, 'imob_a': imob_a, 'contrato_a': contrato_a, 'contrato_b': contrato_b}


@pytest.fixture
def client_a(client, cenario):
    client.force_login(cenario['user'])
    return client


@pytest.mark.django_db
class TestDashboardGeralIsolamento:
    def test_contadores_e_listas_so_do_usuario(self, client_a, cenario):
        resp = client_a.get(reverse('core:dashboard'))
        assert resp.status_code == 200
        ctx = resp.context
        assert ctx['total_imobiliarias'] == 1
        assert ctx['total_contratos'] == 1
        assert ctx['total_compradores'] == 1
        assert ctx['total_imoveis'] == 1
        imobs = {p.contrato.imobiliaria_id for p in ctx['parcelas_vencidas_lista']}
        assert imobs == {cenario['imob_a'].pk}
        assert ctx['parcelas_vencidas'] == sum(
            1 for p in cenario['contrato_a'].parcelas.filter(pago=False, data_vencimento__lt=date.today())
        )
        assert 'Fulano Isola Beta' not in resp.content.decode()

    def test_cache_nao_vaza_entre_escopos(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        resp = client.get(reverse('core:dashboard'))
        assert resp.context['total_contratos'] == 2
        client.force_login(cenario['user'])
        resp = client.get(reverse('core:dashboard'))
        assert resp.context['total_contratos'] == 1


@pytest.mark.django_db
class TestBuscaGlobalIsolamento:
    def _titulos(self, client, q):
        data = client.get(reverse('core:api_busca_global'), {'q': q}).json()
        return {(r['tipo'], r['titulo']) for r in data['results']}

    def test_contratos_compradores_imoveis_so_do_usuario(self, client_a, cenario):
        titulos = self._titulos(client_a, 'Isola')
        assert ('contrato', 'CTR-ISOLA-A') in titulos
        assert ('comprador', 'Fulano Isola Alfa') in titulos
        assert ('imovel', 'Lote Isola A') in titulos
        assert ('contrato', 'CTR-ISOLA-B') not in titulos
        assert ('comprador', 'Fulano Isola Beta') not in titulos
        assert ('imovel', 'Lote Isola B') not in titulos
        assert ('imovel', 'Lote Isola B2') not in titulos

    def test_busca_por_email_de_outro_tenant_nao_retorna(self, client_a, cenario):
        assert self._titulos(client_a, 'beta@isola') == set()

    def test_superusuario_ve_todos(self, client, cenario):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        titulos = self._titulos(client, 'Isola')
        assert ('contrato', 'CTR-ISOLA-B') in titulos
        assert ('comprador', 'Fulano Isola Beta') in titulos
        assert ('imovel', 'Lote Isola B2') in titulos
