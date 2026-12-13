"""
HU-15 — Índices econômicos são globais: só o administrador do sistema
(staff/superuser) cria, edita, exclui ou importa. Usuário comum das
imobiliárias apenas consulta.
"""
import json
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse

from contratos.models import IndiceReajuste
from core.hashids_utils import encode_id
from tests.fixtures.factories import AcessoUsuarioFactory, UserFactory


@pytest.fixture
def indice(db):
    return IndiceReajuste.objects.create(
        tipo_indice='IPCA', ano=2026, mes=3, valor=Decimal('0.50'), fonte='IBGE',
    )


@pytest.fixture
def client_comum(client, db):
    acesso = AcessoUsuarioFactory()
    client.force_login(acesso.usuario)
    return client


@pytest.fixture
def client_staff(client, db):
    client.force_login(UserFactory(is_staff=True))
    return client


@pytest.mark.django_db
class TestUsuarioComumNaoAlteraIndices:
    def test_lista_continua_liberada_sem_acoes(self, client_comum, indice):
        resp = client_comum.get(reverse('contratos:indices_listar'))
        assert resp.status_code == 200
        assert resp.context['pode_alterar_indices'] is False
        assert reverse('contratos:indices_criar') not in resp.content.decode()

    def test_criar_negado(self, client_comum):
        url = reverse('contratos:indices_criar')
        assert client_comum.get(url).status_code == 403
        resp = client_comum.post(url, {
            'tipo_indice': 'IGPM', 'ano': 2026, 'mes': 4, 'valor': '0.30', 'fonte': 'Manual',
        })
        assert resp.status_code == 403
        assert not IndiceReajuste.objects.filter(tipo_indice='IGPM').exists()

    def test_editar_negado(self, client_comum, indice):
        url = reverse('contratos:indices_editar', kwargs={'hid': encode_id(indice.pk)})
        resp = client_comum.post(url, {
            'tipo_indice': 'IPCA', 'ano': 2026, 'mes': 3, 'valor': '9.99', 'fonte': 'IBGE',
        })
        assert resp.status_code == 403
        indice.refresh_from_db()
        assert indice.valor == Decimal('0.50')

    def test_excluir_negado(self, client_comum, indice):
        url = reverse('contratos:indices_excluir', kwargs={'hid': encode_id(indice.pk)})
        assert client_comum.post(url).status_code == 403
        assert IndiceReajuste.objects.filter(pk=indice.pk).exists()

    @patch('contratos.views.requests.get')
    def test_importar_negado(self, mock_get, client_comum):
        resp = client_comum.post(
            reverse('contratos:indices_importar'),
            data=json.dumps({'tipo_indice': 'IPCA'}),
            content_type='application/json',
        )
        assert resp.status_code == 403
        assert resp.json()['success'] is False
        mock_get.assert_not_called()


@pytest.mark.django_db
class TestStaffAlteraIndices:
    def test_staff_ve_acoes_e_cria(self, client_staff):
        resp = client_staff.get(reverse('contratos:indices_listar'))
        assert resp.context['pode_alterar_indices'] is True

        resp = client_staff.post(reverse('contratos:indices_criar'), {
            'tipo_indice': 'IGPM', 'ano': 2026, 'mes': 4, 'valor': '0.30', 'fonte': 'Manual',
        })
        assert resp.status_code == 302

    def test_staff_exclui(self, client_staff, indice):
        url = reverse('contratos:indices_excluir', kwargs={'hid': encode_id(indice.pk)})
        assert client_staff.post(url).status_code == 302
        assert not IndiceReajuste.objects.filter(pk=indice.pk).exists()
