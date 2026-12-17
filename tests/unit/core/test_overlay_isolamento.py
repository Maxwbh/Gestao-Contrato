"""
HU-22 — isolamento da planta baixa (LoteamentoOverlay) entre imobiliárias.

A planta era localizada só pelo nome do loteamento: duas imobiliárias com
loteamentos de mesmo nome viam (mapa, página do loteamento, API) a planta
uma da outra, e o upload pela API (`get_or_create(nome_loteamento=...)`)
sobrescrevia a planta já existente da outra imobiliária.

Agora a planta pertence a uma imobiliária (chave imobiliária + loteamento).
Planta sem imobiliária (legado ambíguo) só aparece para staff/superuser.
"""
import importlib
import json
from decimal import Decimal

import pytest
from django.apps import apps as django_apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import LoteamentoOverlay
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ImobiliariaFactory, ImovelFactory, SuperUserFactory, UserFactory,
)

# PNG 1×1 válido
_PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082'
)

NOME = 'Jardim Comum'


def _overlay(imobiliaria, nome=NOME, arquivo='planta.png', **extra):
    dados = dict(
        imobiliaria=imobiliaria,
        nome_loteamento=nome,
        imagem=SimpleUploadedFile(arquivo, _PNG, content_type='image/png'),
        lat_sw=Decimal('-19.4700000'), lng_sw=Decimal('-44.2500000'),
        lat_ne=Decimal('-19.4600000'), lng_ne=Decimal('-44.2400000'),
        ativo=True,
    )
    dados.update(extra)
    return LoteamentoOverlay.objects.create(**dados)


@pytest.fixture
def cenario(db, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    acesso = AcessoUsuarioFactory()
    imob_a = acesso.imobiliaria
    imob_b = ImobiliariaFactory()
    ImovelFactory(imobiliaria=imob_a, loteamento=NOME,
                  latitude=Decimal('-19.46'), longitude=Decimal('-44.24'))
    ImovelFactory(imobiliaria=imob_b, loteamento=NOME,
                  latitude=Decimal('-19.47'), longitude=Decimal('-44.25'))
    return {'usuario_a': acesso.usuario, 'imob_a': imob_a, 'imob_b': imob_b}


def _url_api(nome=NOME):
    return reverse('core:api_overlay_loteamento', kwargs={'nome': nome})


def _url_detalhe(nome=NOME):
    return reverse('core:loteamento_detalhe', kwargs={'nome': nome})


@pytest.mark.django_db
class TestUsuarioNaoVePlantaDeOutraImobiliaria:
    def test_mapa_de_imoveis_nao_traz_planta_alheia(self, client, cenario):
        ov_b = _overlay(cenario['imob_b'], arquivo='planta_b.png')
        client.force_login(cenario['usuario_a'])

        resp = client.get(reverse('core:listar_imoveis'))

        assert resp.status_code == 200
        assert ov_b.imagem.url not in resp.context['overlays_json']
        assert json.loads(resp.context['overlays_json']) == {}

    def test_mapa_de_imoveis_traz_a_propria_planta(self, client, cenario):
        _overlay(cenario['imob_b'], arquivo='planta_b.png')
        ov_a = _overlay(cenario['imob_a'], arquivo='planta_a.png')
        client.force_login(cenario['usuario_a'])

        overlays = json.loads(client.get(reverse('core:listar_imoveis')).context['overlays_json'])

        assert overlays[NOME]['url'].endswith(ov_a.imagem.url)

    def test_pagina_do_loteamento_nao_traz_planta_alheia(self, client, cenario):
        _overlay(cenario['imob_b'], arquivo='planta_b.png')
        client.force_login(cenario['usuario_a'])

        resp = client.get(_url_detalhe())

        assert resp.status_code == 200
        assert resp.context['overlay_json'] is None

    def test_pagina_do_loteamento_traz_a_propria_planta(self, client, cenario):
        _overlay(cenario['imob_b'], arquivo='planta_b.png')
        ov_a = _overlay(cenario['imob_a'], arquivo='planta_a.png')
        client.force_login(cenario['usuario_a'])

        resp = client.get(_url_detalhe())

        assert json.loads(resp.context['overlay_json'])['url'].endswith(ov_a.imagem.url)

    def test_api_get_nao_entrega_planta_alheia(self, client, cenario):
        ov_b = _overlay(cenario['imob_b'], arquivo='planta_b.png')
        client.force_login(cenario['usuario_a'])

        resp = client.get(_url_api())

        assert resp.status_code == 200
        assert resp.json() == {'overlay': None}
        assert ov_b.imagem.url not in resp.content.decode()

    def test_api_get_entrega_a_propria_planta(self, client, cenario):
        _overlay(cenario['imob_b'], arquivo='planta_b.png')
        ov_a = _overlay(cenario['imob_a'], arquivo='planta_a.png')
        client.force_login(cenario['usuario_a'])

        resp = client.get(_url_api())

        assert resp.json()['overlay']['url'].endswith(ov_a.imagem.url)

    def test_planta_sem_imobiliaria_nao_aparece_para_usuario_comum(self, client, cenario):
        _overlay(None, arquivo='planta_legado.png')
        client.force_login(cenario['usuario_a'])

        assert json.loads(client.get(reverse('core:listar_imoveis')).context['overlays_json']) == {}
        assert client.get(_url_detalhe()).context['overlay_json'] is None
        assert client.get(_url_api()).json() == {'overlay': None}


@pytest.mark.django_db
class TestUploadNaoSobrescrevePlantaDeOutraImobiliaria:
    def _post(self, client, **extra):
        dados = {
            'lat_sw': '-19.5', 'lng_sw': '-44.3', 'lat_ne': '-19.4', 'lng_ne': '-44.2',
            'opacidade': '0.5',
            'imagem': SimpleUploadedFile('nova.png', _PNG, content_type='image/png'),
        }
        dados.update(extra)
        return client.post(_url_api(), dados)

    def test_usuario_comum_nao_grava_planta(self, client, cenario):
        ov_b = _overlay(cenario['imob_b'], arquivo='planta_b.png')
        imagem_antes = ov_b.imagem.name
        client.force_login(cenario['usuario_a'])

        resp = self._post(client, imobiliaria=cenario['imob_b'].pk)

        assert resp.status_code == 403
        ov_b.refresh_from_db()
        assert ov_b.imagem.name == imagem_antes
        assert ov_b.lat_sw == Decimal('-19.4700000')

    def test_staff_gravando_para_a_nao_sobrescreve_planta_de_b(self, client, cenario):
        ov_b = _overlay(cenario['imob_b'], arquivo='planta_b.png')
        imagem_antes = ov_b.imagem.name
        client.force_login(SuperUserFactory())

        resp = self._post(client, imobiliaria=cenario['imob_a'].pk)

        assert resp.status_code == 200
        assert resp.json()['created'] is True
        ov_b.refresh_from_db()
        assert ov_b.imagem.name == imagem_antes
        assert ov_b.lat_sw == Decimal('-19.4700000')
        ov_a = LoteamentoOverlay.objects.get(imobiliaria=cenario['imob_a'], nome_loteamento=NOME)
        assert ov_a.lat_sw == Decimal('-19.5')

    def test_staff_regravando_atualiza_a_planta_da_mesma_imobiliaria(self, client, cenario):
        ov_a = _overlay(cenario['imob_a'], arquivo='planta_a.png')
        client.force_login(SuperUserFactory())

        resp = self._post(client, imobiliaria=cenario['imob_a'].pk)

        assert resp.json() == {'ok': True, 'created': False, 'id': ov_a.pk}
        assert LoteamentoOverlay.objects.filter(nome_loteamento=NOME).count() == 1

    def test_staff_sem_imobiliaria_com_nome_ambiguo_recebe_400(self, client, cenario):
        client.force_login(SuperUserFactory())

        resp = self._post(client)

        assert resp.status_code == 400
        assert not LoteamentoOverlay.objects.exists()

    def test_staff_sem_imobiliaria_com_nome_de_uma_so_imobiliaria(self, client, cenario):
        ImovelFactory(imobiliaria=cenario['imob_b'], loteamento='Só da B')
        client.force_login(SuperUserFactory())
        dados = {
            'lat_sw': '-19.5', 'lng_sw': '-44.3', 'lat_ne': '-19.4', 'lng_ne': '-44.2',
            'imagem': SimpleUploadedFile('nova.png', _PNG, content_type='image/png'),
        }

        resp = client.post(_url_api('Só da B'), dados)

        assert resp.status_code == 200
        assert LoteamentoOverlay.objects.get(nome_loteamento='Só da B').imobiliaria == cenario['imob_b']

    def test_imobiliaria_inexistente_da_404(self, client, cenario):
        client.force_login(SuperUserFactory())
        assert self._post(client, imobiliaria=999999).status_code == 404

    def test_novo_upload_grava_arquivo_em_pasta_da_imobiliaria(self, client, cenario):
        client.force_login(SuperUserFactory())

        self._post(client, imobiliaria=cenario['imob_a'].pk)

        ov = LoteamentoOverlay.objects.get(imobiliaria=cenario['imob_a'])
        assert ov.imagem.name.startswith(f'loteamento/overlays/{cenario["imob_a"].pk}/')


@pytest.mark.django_db
class TestStaffVeTodas:
    def test_superuser_ve_planta_de_qualquer_imobiliaria_e_sem_vinculo(self, client, cenario):
        ov_b = _overlay(cenario['imob_b'], arquivo='planta_b.png')
        client.force_login(SuperUserFactory())

        assert json.loads(client.get(_url_api()).content)['overlay']['url'].endswith(ov_b.imagem.url)
        assert client.get(_url_detalhe()).context['overlay_json'] is not None
        assert NOME in json.loads(client.get(reverse('core:listar_imoveis')).context['overlays_json'])

        ov_b.delete()
        _overlay(None, arquivo='planta_legado.png')
        assert client.get(_url_api()).json()['overlay'] is not None
        assert client.get(_url_detalhe()).context['overlay_json'] is not None

    def test_staff_nao_superuser_sem_acesso_nao_ve(self, client, cenario):
        # D30: só o superusuário é global; staff segue as permissões concedidas.
        _overlay(cenario['imob_b'], arquivo='planta_b.png')
        client.force_login(UserFactory(is_staff=True))

        resp = client.get(_url_api())
        assert resp.status_code != 200 or resp.json()['overlay'] is None


@pytest.mark.django_db
class TestMigracaoDeDados:
    """Migração 0036: liga plantas antigas à imobiliária quando o nome é inequívoco."""

    def _migracao(self):
        return importlib.import_module('core.migrations.0036_loteamentooverlay_imobiliaria')

    def test_liga_quando_nome_existe_em_uma_so_imobiliaria(self, cenario):
        ImovelFactory(imobiliaria=cenario['imob_b'], loteamento='Residencial Único')
        ov_unico = _overlay(None, nome='residencial único', arquivo='u.png')
        ov_ambiguo = _overlay(None, nome=NOME, arquivo='a.png')
        ov_orfao = _overlay(None, nome='Sem Imóveis', arquivo='o.png')
        arquivo_antes = ov_unico.imagem.name

        self._migracao().vincular_plantas_existentes(django_apps, None)

        ov_unico.refresh_from_db()
        ov_ambiguo.refresh_from_db()
        ov_orfao.refresh_from_db()
        assert ov_unico.imobiliaria == cenario['imob_b']
        assert ov_ambiguo.imobiliaria is None
        assert ov_orfao.imobiliaria is None
        assert ov_unico.imagem.name == arquivo_antes  # o arquivo antigo não é movido
