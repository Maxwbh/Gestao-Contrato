"""
Revisão final (hml → main) — regressões do app core.

1. Upload de planta pela API sem `imobiliaria`: uma imobiliária com vários
   imóveis no loteamento não pode virar "ambígua" (ordering do Imovel poluía o
   DISTINCT).
2. Edição de acesso de usuário desativado: o próprio usuário do acesso segue
   válido no formulário (sem abrir D30).
3. Lista de imóveis: overlays só pelo helper com escopo (bloco sem escopo
   removido).
4. `check --deploy`: TEST_MODE ausente / ativo com DEBUG=False.
"""
import json
from decimal import Decimal

import pytest
from django.core.checks import Error, Warning
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from core.checks import verificar_test_mode
from core.forms import AcessoUsuarioForm
from core.models import LoteamentoOverlay, PerfilUsuario
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContabilidadeFactory, ImobiliariaFactory, ImovelFactory,
    SuperUserFactory, UserFactory,
)

_PNG = bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082'
)


def _overlay_post(nome):
    return reverse('core:api_overlay_loteamento', kwargs={'nome': nome})


# ── 1. API de overlay ───────────────────────────────────────────────────────
@pytest.mark.django_db
def test_overlay_sem_imobiliaria_com_varios_imoveis_da_mesma_dona(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    imob = ImobiliariaFactory()
    ImovelFactory(imobiliaria=imob, loteamento='Vila Única', identificacao='Lote 1')
    ImovelFactory(imobiliaria=imob, loteamento='Vila Única', identificacao='Lote 2')
    client.force_login(SuperUserFactory())

    resp = client.post(_overlay_post('Vila Única'), {
        'lat_sw': '-19.5', 'lng_sw': '-44.3', 'lat_ne': '-19.4', 'lng_ne': '-44.2',
        'imagem': SimpleUploadedFile('p.png', _PNG, content_type='image/png'),
    })

    assert resp.status_code == 200, resp.content
    assert LoteamentoOverlay.objects.get(nome_loteamento='Vila Única').imobiliaria == imob


# ── 2. Edição de acesso de usuário desativado ──────────────────────────────
def _admin(user):
    user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
    user.perfil.save()
    return user


@pytest.fixture
def escopo(db):
    cont = ContabilidadeFactory()
    im_a = ImobiliariaFactory(contabilidade=cont)
    gestor = _admin(UserFactory())
    AcessoUsuarioFactory(usuario=gestor, contabilidade=cont, imobiliaria=im_a)
    return {'cont': cont, 'im_a': im_a, 'gestor': gestor}


def _dados(acesso):
    return {'usuario': acesso.usuario_id, 'contabilidade': acesso.contabilidade_id,
            'imobiliaria': acesso.imobiliaria_id, 'pode_editar': 'on'}


@pytest.mark.django_db
class TestEdicaoAcessoUsuarioDesativado:
    def test_superusuario_edita_acesso_de_desativado(self, escopo):
        desativado = UserFactory()
        ac = AcessoUsuarioFactory(usuario=desativado, contabilidade=escopo['cont'],
                                  imobiliaria=escopo['im_a'])
        desativado.is_active = False
        desativado.save()

        form = AcessoUsuarioForm(_dados(ac), instance=ac, cadastrador=SuperUserFactory())

        assert form.is_valid(), form.errors

    def test_admin_local_edita_acesso_de_desativado_do_escopo(self, escopo):
        desativado = UserFactory()
        ac = AcessoUsuarioFactory(usuario=desativado, contabilidade=escopo['cont'],
                                  imobiliaria=escopo['im_a'], ativo=False)
        desativado.is_active = False
        desativado.save()

        form = AcessoUsuarioForm(_dados(ac), instance=ac, cadastrador=escopo['gestor'])

        assert form.is_valid(), form.errors

    def test_so_o_proprio_usuario_do_acesso_e_liberado(self, escopo):
        desativado = UserFactory()
        ac = AcessoUsuarioFactory(usuario=desativado, contabilidade=escopo['cont'],
                                  imobiliaria=escopo['im_a'])
        outro_desativado = UserFactory(is_active=False)
        desativado.is_active = False
        desativado.save()

        form = AcessoUsuarioForm(instance=ac, cadastrador=escopo['gestor'])
        ids = set(form.fields['usuario'].queryset.values_list('pk', flat=True))

        assert desativado.pk in ids
        assert outro_desativado.pk not in ids

    def test_admin_local_continua_sem_alcancar_staff_desativado(self, escopo):
        staff = UserFactory(is_staff=True)
        ac = AcessoUsuarioFactory(usuario=staff, contabilidade=escopo['cont'],
                                  imobiliaria=escopo['im_a'])
        staff.is_active = False
        staff.save()

        form = AcessoUsuarioForm(_dados(ac), instance=ac, cadastrador=escopo['gestor'])

        assert not form.is_valid()
        assert 'usuario' in form.errors

    def test_criacao_continua_recusando_desativado(self, escopo):
        desativado = UserFactory()
        AcessoUsuarioFactory(usuario=desativado, contabilidade=escopo['cont'],
                             imobiliaria=escopo['im_a'])
        desativado.is_active = False
        desativado.save()

        form = AcessoUsuarioForm({'usuario': desativado.pk, 'contabilidade': escopo['cont'].pk,
                                  'imobiliaria': escopo['im_a'].pk},
                                 cadastrador=SuperUserFactory())

        assert not form.is_valid()
        assert 'usuario' in form.errors


# ── 3. Lista de imóveis: overlays só do escopo ──────────────────────────────
@pytest.mark.django_db
def test_lista_de_imoveis_nao_mostra_planta_de_outra_imobiliaria(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    acesso = AcessoUsuarioFactory()
    outra = ImobiliariaFactory()
    ImovelFactory(imobiliaria=acesso.imobiliaria, loteamento='Mesmo Nome',
                  latitude=Decimal('-19.46'), longitude=Decimal('-44.24'))
    LoteamentoOverlay.objects.create(
        imobiliaria=outra, nome_loteamento='Mesmo Nome',
        imagem=SimpleUploadedFile('b.png', _PNG, content_type='image/png'),
        lat_sw=Decimal('-19.47'), lng_sw=Decimal('-44.25'),
        lat_ne=Decimal('-19.46'), lng_ne=Decimal('-44.24'), ativo=True)
    client.force_login(acesso.usuario)

    ctx = client.get(reverse('core:listar_imoveis')).context

    assert json.loads(ctx['overlays_json']) == {}


# ── 4. Verificação de deploy do TEST_MODE ───────────────────────────────────
@pytest.fixture
def sem_test_mode_no_ambiente(monkeypatch):
    import decouple
    monkeypatch.delenv('TEST_MODE', raising=False)
    monkeypatch.setattr(decouple, 'config', lambda nome, default=None, **kw: default)


class TestCheckTestMode:
    @override_settings(DEBUG=False, TEST_MODE=True)
    def test_erro_sem_variavel_com_debug_false(self, sem_test_mode_no_ambiente):
        msgs = verificar_test_mode()
        assert any(isinstance(m, Error) and m.id == 'core.E001' for m in msgs)
        assert any(isinstance(m, Warning) and m.id == 'core.W001' for m in msgs)

    @override_settings(DEBUG=False, TEST_MODE=True)
    def test_aviso_quando_test_mode_ativo_explicito(self, monkeypatch):
        monkeypatch.setenv('TEST_MODE', 'True')
        msgs = verificar_test_mode()
        assert [m.id for m in msgs] == ['core.W001']
        assert isinstance(msgs[0], Warning) and not isinstance(msgs[0], Error)

    @override_settings(DEBUG=False, TEST_MODE=False)
    def test_producao_configurada_sem_mensagens(self, monkeypatch):
        monkeypatch.setenv('TEST_MODE', 'False')
        assert verificar_test_mode() == []

    @override_settings(DEBUG=True, TEST_MODE=True)
    def test_debug_true_nao_reclama(self, sem_test_mode_no_ambiente):
        assert verificar_test_mode() == []

    def test_registrada_so_para_deploy(self):
        from django.core.checks import registry
        assert verificar_test_mode in registry.registry.get_checks(include_deployment_checks=True)
        assert verificar_test_mode not in registry.registry.get_checks(include_deployment_checks=False)
