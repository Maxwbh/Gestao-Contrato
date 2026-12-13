"""
HU-22 — mapa de lotes com planta baixa (LoteamentoOverlay).

ImovelListView.get_context_data usava `request` em vez de `self.request` ao
montar a URL da imagem do overlay: /imoveis/ respondia 500 sempre que havia
um overlay ativo para um loteamento listado.
"""
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from tests.fixtures.factories import ImovelFactory, SuperUserFactory

# PNG 1×1 válido
_PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082'
)


@pytest.mark.django_db
def test_lista_de_imoveis_com_overlay_ativo(client, settings, tmp_path):
    from core.models import LoteamentoOverlay
    settings.MEDIA_ROOT = tmp_path
    ImovelFactory(loteamento='Residencial Vale Verde')
    LoteamentoOverlay.objects.create(
        nome_loteamento='Residencial Vale Verde',
        imagem=SimpleUploadedFile('planta.png', _PNG, content_type='image/png'),
        lat_sw=Decimal('-19.4700000'), lng_sw=Decimal('-44.2500000'),
        lat_ne=Decimal('-19.4600000'), lng_ne=Decimal('-44.2400000'),
        ativo=True,
    )
    client.force_login(SuperUserFactory())

    resp = client.get(reverse('core:listar_imoveis'))

    assert resp.status_code == 200
    assert 'Residencial Vale Verde' in resp.context['overlays_json']
    assert 'http://testserver/' in resp.context['overlays_json']
