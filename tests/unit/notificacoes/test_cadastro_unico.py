"""
Cadastro único de E-mail e WhatsApp e SMS pelos parâmetros TWILIO_*.

Só dados fictícios.
"""
from unittest.mock import patch

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import ParametroSistema
from core.parametros import invalidar_cache
from notificacoes.models import ConfiguracaoEmail, ConfiguracaoWhatsApp
from notificacoes.services import ServicoSMS


def _email(nome='SMTP fictício', **kw):
    dados = dict(nome=nome, host='smtp.exemplo.com.br', porta=587, usuario='u',
                 senha='s', email_remetente='contato@exemplo.com.br', nome_remetente='Ficticio')
    dados.update(kw)
    return ConfiguracaoEmail.objects.create(**dados)


@pytest.mark.django_db
class TestTravaNoBanco:
    def test_segundo_email_recusado(self):
        _email()
        with pytest.raises(IntegrityError), transaction.atomic():
            _email('Outro')

    def test_segundo_whatsapp_recusado(self):
        ConfiguracaoWhatsApp.objects.create(nome='A', provedor='EVOLUTION', instancia='a')
        with pytest.raises(IntegrityError), transaction.atomic():
            ConfiguracaoWhatsApp.objects.create(nome='B', provedor='EVOLUTION', instancia='b')


@pytest.mark.django_db
class TestTelas:
    @pytest.fixture
    def su(self, client, django_user_model):
        u = django_user_model.objects.create_superuser('su-ficticio', 'su@exemplo.com.br', 'x')
        client.force_login(u)
        return client

    def test_lista_sem_cadastro_abre_o_formulario(self, su):
        resp = su.get(reverse('notificacoes:listar_config_email'))
        assert resp.status_code == 302
        assert resp.url == reverse('notificacoes:criar_config_email')

    def test_lista_com_cadastro_abre_o_registro(self, su):
        cfg = _email()
        resp = su.get(reverse('notificacoes:listar_config_email'))
        assert resp.url == reverse('notificacoes:editar_config_email', kwargs={'pk': cfg.pk})

    def test_novo_com_cadastro_abre_o_registro(self, su):
        cfg = ConfiguracaoWhatsApp.objects.create(nome='A', provedor='EVOLUTION', instancia='a')
        resp = su.get(reverse('notificacoes:criar_config_whatsapp'))
        assert resp.url == reverse('notificacoes:editar_config_whatsapp', kwargs={'pk': cfg.pk})

    def test_sem_login_nao_redireciona_para_o_registro(self, client):
        _email()
        resp = client.get(reverse('notificacoes:criar_config_email'))
        assert 'editar' not in resp.get('Location', '')

    def test_admin_nao_oferece_adicionar_com_cadastro(self, su):
        _email()
        assert su.get('/admin/notificacoes/configuracaoemail/add/').status_code == 403


@pytest.mark.django_db
class TestSMSPelosParametros:
    def _param(self, chave, valor, tipo='str'):
        p, _ = ParametroSistema.objects.get_or_create(chave=chave, defaults={'tipo': tipo, 'grupo': 'twilio'})
        p.tipo = tipo
        p.valor = valor
        p.save()

    def test_sem_parametros_recusa(self, settings):
        settings.TEST_MODE = False
        settings.TWILIO_ACCOUNT_SID = settings.TWILIO_AUTH_TOKEN = settings.TWILIO_PHONE_NUMBER = ''
        invalidar_cache()
        with pytest.raises(ValueError, match='Twilio não configurado'):
            ServicoSMS.enviar('+5531900000000', 'oi')

    def test_usa_os_parametros(self, settings):
        settings.TEST_MODE = False
        self._param('TWILIO_ACCOUNT_SID', 'AC' + '0' * 32)
        self._param('TWILIO_AUTH_TOKEN', 'token-ficticio', 'secret')
        self._param('TWILIO_PHONE_NUMBER', '+15550000000')
        invalidar_cache()
        with patch('notificacoes.services.Client') as cli:
            cli.return_value.messages.create.return_value.sid = 'SM1'
            ok, sid = ServicoSMS.enviar('+5531900000000', 'oi')
        assert (ok, sid) == (True, 'SM1')
        cli.assert_called_once_with('AC' + '0' * 32, 'token-ficticio')
        assert cli.return_value.messages.create.call_args.kwargs['from_'] == '+15550000000'
