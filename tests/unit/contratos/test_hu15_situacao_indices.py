"""
HU-15 (revisão de UX, entrega 3) — situação de cada índice na tela.

Cada índice mostra a última competência, a última tentativa de importação e
os contratos afetados. Publicação pendente (a fonte respondeu sem o mês novo)
é diferente de erro de consulta (fonte indisponível): a primeira informa a
competência aguardada; a segunda oferece nova tentativa. A importação isolada
não altera parcelas.
"""
import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
import requests as _requests
from django.contrib.auth.models import Permission
from django.urls import reverse

from contratos.models import IndiceReajuste, UltimaConsultaIndice
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
    SuperUserFactory, UserFactory,
)
from contratos.models import TipoCorrecao


def _importar(client, tipo):
    return client.post(reverse('contratos:indices_importar'),
                       data=json.dumps({'tipo_indice': tipo}), content_type='application/json')


def _card(resp, tipo):
    return next(s for s in resp.context['estatisticas_indices'] if s['tipo'] == tipo)


@pytest.fixture
def admin_client(client, db):
    client.force_login(SuperUserFactory())
    return client


@pytest.fixture
def igpm_maio(db):
    return IndiceReajuste.objects.create(
        tipo_indice='IGPM', ano=2026, mes=5, valor=Decimal('0.84'), fonte='BCB',
        numero_indice=Decimal('1000'),
    )


@pytest.mark.django_db
class TestUltimaTentativa:
    @patch('contratos.views.requests.get')
    def test_erro_de_consulta_registra_e_oferece_nova_tentativa(self, mock_get, admin_client, igpm_maio):
        mock_get.side_effect = _requests.exceptions.ConnectionError('fora do ar')
        with patch('time.sleep'):
            resp = _importar(admin_client, 'IGPM')
        assert resp.status_code == 502
        t = UltimaConsultaIndice.objects.get(tipo_indice='IGPM')
        assert t.situacao == UltimaConsultaIndice.ERRO_CONSULTA and t.falhou
        assert IndiceReajuste.objects.filter(tipo_indice='IGPM').count() == 1

        lista = admin_client.get(reverse('contratos:indices_listar'))
        card = _card(lista, 'IGPM')
        assert card['tentativa'].pk == t.pk
        html = lista.content.decode()
        assert 'Erro de consulta à fonte: a fonte não respondeu como esperado' in html
        assert 'Tentar novamente IGPM' in html
        assert 'Publicação pendente: a fonte ainda não divulgou' not in html

    @patch('contratos.views.requests.get')
    def test_publicacao_pendente_informa_competencia_aguardada(self, mock_get, admin_client, igpm_maio):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [])
        resp = _importar(admin_client, 'IGPM')
        assert resp.json()['situacao'] == 'publicacao_pendente'
        t = UltimaConsultaIndice.objects.get(tipo_indice='IGPM')
        assert t.situacao == UltimaConsultaIndice.PUBLICACAO_PENDENTE and not t.falhou
        assert t.competencia_aguardada == '06/2026'

        html = admin_client.get(reverse('contratos:indices_listar')).content.decode()
        assert 'Publicação pendente: a fonte ainda não divulgou 06/2026' in html
        assert 'Erro de consulta à fonte: a fonte não respondeu' not in html

    @patch('contratos.views.requests.get')
    def test_importacao_concluida_mostra_ultima_competencia(self, mock_get, admin_client):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [
            {'data': '01/04/2026', 'valor': '2.73'},
            {'data': '01/05/2026', 'valor': '0.84'},
        ])
        assert _importar(admin_client, 'IGPM').json()['success'] is True
        assert UltimaConsultaIndice.objects.get(tipo_indice='IGPM').situacao == 'importado'
        lista = admin_client.get(reverse('contratos:indices_listar'))
        card = _card(lista, 'IGPM')
        assert card['ultimo'].periodo == '05/2026'
        assert card['competencia_aguardada'] == '06/2026'
        assert 'próxima competência aguardada: 06/2026' in lista.content.decode()

    def test_sem_tentativa_mostra_competencia_aguardada(self, admin_client, igpm_maio):
        html = admin_client.get(reverse('contratos:indices_listar')).content.decode()
        assert 'Última tentativa: nenhuma registrada; competência aguardada: 06/2026' in html


@pytest.mark.django_db
class TestAtualizadosSoQuandoMuda:
    @patch('contratos.views.requests.get')
    def test_reimportar_igual_nao_conta_como_atualizado(self, mock_get, admin_client):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [
            {'data': '01/04/2026', 'valor': '2.73'},
            {'data': '01/05/2026', 'valor': '0.84'},
        ])
        _importar(admin_client, 'IGPM')
        resp = admin_client.post(reverse('contratos:indices_importar'),
                                 data=json.dumps({'tipo_indice': 'IGPM', 'ano_inicio': 2026, 'mes_inicio': 4}),
                                 content_type='application/json')
        data = resp.json()
        assert data['created'] == 0
        assert data['updated'] == 0
        assert data['sem_mudanca'] == 2
        assert 'sem alteração' in data['message']

    @patch('contratos.views.requests.get')
    def test_reimportar_com_valor_novo_conta_como_atualizado(self, mock_get, admin_client):
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [
            {'data': '01/04/2026', 'valor': '2.73'},
        ])
        _importar(admin_client, 'IGPM')
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [
            {'data': '01/04/2026', 'valor': '2.80'},
        ])
        resp = admin_client.post(reverse('contratos:indices_importar'),
                                 data=json.dumps({'tipo_indice': 'IGPM', 'ano_inicio': 2026, 'mes_inicio': 4}),
                                 content_type='application/json')
        assert resp.json()['updated'] == 1


@pytest.mark.django_db
class TestContratosAfetados:
    def test_conta_so_ativos_do_indice_no_escopo_do_usuario(self, client):
        imob_a, imob_b = ImobiliariaFactory(), ImobiliariaFactory()
        for _ in range(2):
            ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a), tipo_correcao=TipoCorrecao.IGPM)
        ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_a), tipo_correcao=TipoCorrecao.IPCA)
        ContratoFactory(imovel=ImovelFactory(imobiliaria=imob_b), tipo_correcao=TipoCorrecao.IGPM)

        user = UserFactory()
        user.user_permissions.add(Permission.objects.get(
            content_type__app_label='contratos', codename='view_indicereajuste'))
        AcessoUsuarioFactory(usuario=user, imobiliaria=imob_a, contabilidade=imob_a.contabilidade)
        client.force_login(user)

        resp = client.get(reverse('contratos:indices_listar'))
        assert resp.status_code == 200
        assert _card(resp, 'IGPM')['contratos_afetados'] == 2
        assert _card(resp, 'IPCA')['contratos_afetados'] == 1
        assert 'Contratos afetados: <strong>2</strong> ativos' in resp.content.decode()


@pytest.mark.django_db
class TestImportacaoNaoAlteraParcelas:
    @patch('contratos.views.requests.get')
    def test_importacao_isolada_nao_toca_parcelas(self, mock_get, admin_client):
        contrato = ContratoFactory(tipo_correcao=TipoCorrecao.IGPM, numero_parcelas=12,
                                   data_contrato=date(2025, 1, 10))
        antes = list(contrato.parcelas.order_by('numero_parcela').values_list('valor_atual', flat=True))
        assert antes
        mock_get.return_value = MagicMock(status_code=200, json=lambda: [
            {'data': '01/01/2025', 'valor': '0.27'},
            {'data': '01/02/2025', 'valor': '1.06'},
        ])
        assert _importar(admin_client, 'IGPM').json()['success'] is True
        depois = list(contrato.parcelas.order_by('numero_parcela').values_list('valor_atual', flat=True))
        assert depois == antes
