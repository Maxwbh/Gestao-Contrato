"""
HU-20 — A régua global de notificações só é alterada por staff/superuser (ou
quem tem a permissão Django do modelo) e o histórico de notificações é isolado
por imobiliária.
"""
import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from notificacoes.models import RegraNotificacao, TipoGatilho
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
    NotificacaoFactory, ParcelaFactory, RegraNotificacaoFactory, SuperUserFactory,
    UserFactory,
)


def _dados_regra(nome='Nova'):
    return {'nome': nome, 'tipo_gatilho': TipoGatilho.ANTES_VENCIMENTO,
            'dias_offset': '3', 'tipo_notificacao': 'EMAIL', 'ativo': 'on'}


@pytest.mark.django_db
class TestReguaSoStaffAltera:
    def test_usuario_comum_nao_cria_regra(self, client):
        client.force_login(UserFactory())
        client.post(reverse('notificacoes:criar_regra'), _dados_regra())
        assert not RegraNotificacao.objects.exists()

    def test_staff_sem_permissao_nao_cria_regra(self, client):
        """D30: staff só altera a régua com a permissão Django do modelo."""
        client.force_login(UserFactory(is_staff=True))
        client.post(reverse('notificacoes:criar_regra'), _dados_regra())
        assert not RegraNotificacao.objects.exists()

    def test_usuario_comum_nao_edita_regra(self, client):
        regra = RegraNotificacaoFactory(nome='Original', dias_offset=5)
        client.force_login(UserFactory())
        client.post(reverse('notificacoes:editar_regra', args=[regra.pk]),
                    _dados_regra('Alterada'))
        regra.refresh_from_db()
        assert regra.nome == 'Original' and regra.dias_offset == 5

    def test_usuario_comum_nao_exclui_regra(self, client):
        regra = RegraNotificacaoFactory()
        client.force_login(UserFactory())
        client.post(reverse('notificacoes:excluir_regra', args=[regra.pk]))
        assert RegraNotificacao.objects.filter(pk=regra.pk).exists()

    def test_usuario_comum_nao_alterna_regra(self, client):
        regra = RegraNotificacaoFactory(ativo=True)
        client.force_login(UserFactory())
        resp = client.post(reverse('notificacoes:toggle_regra', args=[regra.pk]))
        assert resp.status_code == 403
        regra.refresh_from_db()
        assert regra.ativo is True

    def test_usuario_comum_ainda_le_a_regua_sem_botoes(self, client):
        RegraNotificacaoFactory()
        client.force_login(UserFactory())
        resp = client.get(reverse('notificacoes:listar_regras'))
        assert resp.status_code == 200
        assert resp.context['pode_editar_regra'] is False
        assert b'modalNovaRegra"' not in resp.content.split(b'<!-- Modal Nova Regra -->')[0]

    def test_superusuario_cria_e_alterna_regra(self, client):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        client.post(reverse('notificacoes:criar_regra'), _dados_regra())
        regra = RegraNotificacao.objects.get()
        resp = client.post(reverse('notificacoes:toggle_regra', args=[regra.pk]))
        assert resp.json() == {'sucesso': True, 'ativo': False}

    def test_permissao_django_libera_edicao(self, client):
        user = UserFactory()
        user.user_permissions.add(Permission.objects.get(codename='change_regranotificacao'))
        regra = RegraNotificacaoFactory(nome='Original')
        client.force_login(user)
        client.post(reverse('notificacoes:editar_regra', args=[regra.pk]), _dados_regra('Alterada'))
        regra.refresh_from_db()
        assert regra.nome == 'Alterada'


@pytest.fixture
def historico(db):
    acesso = AcessoUsuarioFactory()
    imob_outra = ImobiliariaFactory()

    def _notif(imob):
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
        return NotificacaoFactory(parcela=ParcelaFactory(contrato=contrato))

    return {
        'usuario': acesso.usuario,
        'minha': _notif(acesso.imobiliaria),
        'alheia': _notif(imob_outra),
        'sem_parcela': NotificacaoFactory(parcela=None),
    }


@pytest.mark.django_db
class TestHistoricoNotificacoesEscopo:
    def test_listar_so_notificacoes_do_usuario(self, client, historico):
        client.force_login(historico['usuario'])
        resp = client.get(reverse('notificacoes:listar'))
        assert list(resp.context['notificacoes']) == [historico['minha']]

    def test_painel_so_notificacoes_do_usuario(self, client, historico):
        client.force_login(historico['usuario'])
        resp = client.get(reverse('notificacoes:painel_mensagens'))
        assert list(resp.context['notificacoes']) == [historico['minha']]
        assert resp.context['total'] == 1

    def test_reenviar_sem_parcela_da_404_para_usuario_comum(self, client, historico):
        client.force_login(historico['usuario'])
        resp = client.post(reverse('notificacoes:reenviar', args=[historico['sem_parcela'].pk]))
        assert resp.status_code == 404

    def test_superuser_ve_todas(self, client, historico):
        client.force_login(SuperUserFactory())
        resp = client.get(reverse('notificacoes:listar'))
        assert len(resp.context['notificacoes']) == 3
