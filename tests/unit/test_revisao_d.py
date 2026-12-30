"""
Revisão — grupo D: chaves do WhatsApp mascaradas, matrícula da importação por
PDF restrita às imobiliárias do usuário e webhooks que não aceitam chamada sem
como conferir a origem.
"""
from unittest.mock import patch

import pytest
from django.urls import reverse

from notificacoes.forms import ConfiguracaoWhatsAppForm
from notificacoes.models import ConfiguracaoWhatsApp
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ImobiliariaFactory, ImovelFactory, SuperUserFactory,
)

CHAVE = 'chave-ficticia-123'
TOKEN = 'token-ficticio-456'


@pytest.fixture
def config_zapi(db):
    return ConfiguracaoWhatsApp.objects.create(
        nome='Z-API fictícia', provedor='ZAPI', ativo=False,
        api_url='https://api.exemplo.com', instancia='inst-ficticia',
        api_key=CHAVE, client_token=TOKEN,
    )


def _dados(config, **extra):
    dados = {
        'nome': config.nome, 'provedor': config.provedor, 'ativo': '',
        'account_sid': '', 'auth_token': '', 'numero_remetente': '',
        'api_url': config.api_url, 'api_key': '', 'instancia': config.instancia,
        'client_token': '',
    }
    dados.update(extra)
    return dados


@pytest.mark.django_db
class TestChavesWhatsApp:
    def test_tela_de_edicao_nao_devolve_as_chaves(self, client, config_zapi):
        client.force_login(SuperUserFactory())
        html = client.get(reverse('notificacoes:editar_config_whatsapp',
                                  kwargs={'pk': config_zapi.pk})).content.decode()
        assert CHAVE not in html and TOKEN not in html
        assert 'type="password" name="api_key"' in html
        assert 'type="password" name="client_token"' in html

    def test_em_branco_mantem_as_chaves(self, config_zapi):
        form = ConfiguracaoWhatsAppForm(data=_dados(config_zapi), instance=config_zapi)
        assert form.is_valid(), form.errors
        form.save()
        config_zapi.refresh_from_db()
        assert config_zapi.api_key == CHAVE and config_zapi.client_token == TOKEN

    def test_valor_novo_substitui(self, config_zapi):
        form = ConfiguracaoWhatsAppForm(
            data=_dados(config_zapi, api_key='nova-chave-ficticia'), instance=config_zapi)
        assert form.is_valid(), form.errors
        form.save()
        config_zapi.refresh_from_db()
        assert config_zapi.api_key == 'nova-chave-ficticia'
        assert config_zapi.client_token == TOKEN


@pytest.mark.django_db
class TestMatriculaImportacao:
    def test_matricula_de_outra_imobiliaria_nao_casa(self):
        from contratos.services.importacao_ia import _match_imovel
        from core.models import get_imobiliarias_editaveis
        acesso = AcessoUsuarioFactory(pode_editar=True)
        alheio = ImovelFactory(imobiliaria=ImobiliariaFactory(), matricula='MAT-FICT-1')
        qs = get_imobiliarias_editaveis(acesso.usuario)
        assert _match_imovel({'matricula': 'MAT-FICT-1'}, None, qs) is None
        assert _match_imovel({'matricula': 'MAT-FICT-1'}) is None
        meu = ImovelFactory(imobiliaria=acesso.imobiliaria, matricula='MAT-FICT-1')
        assert _match_imovel({'matricula': 'MAT-FICT-1'}, None, qs) == meu
        assert alheio.pk != meu.pk


@pytest.mark.django_db
class TestWebhooks:
    def test_twilio_sem_auth_token_recusa(self, client):
        with patch('notificacoes.views._get_twilio_auth_token', return_value=''):
            r = client.post(reverse('notificacoes:webhook_twilio'),
                            {'MessageSid': 'SM-ficticio', 'MessageStatus': 'delivered'})
        assert r.status_code == 403

    def test_twilio_assinatura_invalida_recusa(self, client):
        with patch('notificacoes.views._get_twilio_auth_token', return_value='token-ficticio'):
            r = client.post(reverse('notificacoes:webhook_twilio'),
                            {'MessageSid': 'SM-ficticio', 'MessageStatus': 'delivered'})
        assert r.status_code == 403

    def test_bsp_sem_config_nao_confirma_token_vazio(self, client):
        r = client.get(reverse('notificacoes:webhook_bsp'),
                       {'hub.mode': 'subscribe', 'hub.verify_token': '', 'hub.challenge': '42'})
        assert r.status_code == 403
