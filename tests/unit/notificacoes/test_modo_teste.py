"""
Modo de teste das notificações (decisão D01).

- TEST_MODE vem do ambiente; sem a variável, vale True (padrão seguro).
- Modo ligado: todo envio vai só ao destinatário de teste do canal.
- Modo ligado sem destinatário de teste: envio bloqueado e registrado como
  BLOQUEADA — nunca cai no destinatário real.
- Faixa permanente nas telas internas.
- Auditoria: destinatário original mascarado no log + destino efetivo.
"""
import json
import logging
from unittest.mock import MagicMock, patch

import pytest
from django.core import mail
from django.core.mail import EmailMessage, send_mail
from django.urls import reverse

from notificacoes.modo_teste import (
    EnvioBloqueadoModoTeste, mascarar_destinatario, mascarar_email,
    mascarar_telefone, modo_teste_ativo, resolver_destino,
)
from notificacoes.models import Notificacao, StatusNotificacao, TipoNotificacao
from notificacoes.services import (
    ServicoEmail, ServicoSMS, ServicoWhatsApp, enviar_notificacao,
)

EMAIL_REAL = 'joao.silva@exemplo.com.br'
FONE_REAL = '+5531998761234'
EMAIL_TESTE = 'caixa-teste@exemplo.com.br'
FONE_TESTE = '+5531900000000'

BACKEND_MODO_TESTE = 'notificacoes.email_backend.ModoTesteEmailBackend'
BACKEND_LOCMEM = 'django.core.mail.backends.locmem.EmailBackend'


@pytest.fixture
def modo_teste_com_destino(settings):
    settings.TEST_MODE = True
    settings.TEST_RECIPIENT_EMAIL = EMAIL_TESTE
    settings.TEST_RECIPIENT_PHONE = FONE_TESTE
    return settings


@pytest.fixture
def modo_teste_sem_destino(settings):
    settings.TEST_MODE = True
    settings.TEST_RECIPIENT_EMAIL = ''
    settings.TEST_RECIPIENT_PHONE = ''
    return settings


@pytest.fixture
def twilio(settings, mock_twilio_sms):
    settings.TWILIO_ACCOUNT_SID = 'ACtest000000000000000000000000000000'
    settings.TWILIO_AUTH_TOKEN = 'test_auth_token_000000000000000000'
    settings.TWILIO_PHONE_NUMBER = '+16067334990'
    settings.TWILIO_WHATSAPP_NUMBER = 'whatsapp:+16067334990'
    return mock_twilio_sms


@pytest.fixture
def backend_modo_teste(settings):
    """Liga o backend do modo de teste (o runner do Django força locmem)."""
    settings.EMAIL_BACKEND = BACKEND_MODO_TESTE
    settings.EMAIL_BACKEND_REAL = BACKEND_LOCMEM
    return settings


# =============================================================================
# Mascaramento
# =============================================================================

class TestMascaramento:

    @pytest.mark.parametrize('entrada,esperado', [
        ('joao.silva@dominio.com', 'jo***@dominio.com'),
        ('ab@dominio.com', 'a***@dominio.com'),
        ('a@dominio.com', 'a***@dominio.com'),
        ('  maria@x.com.br ', 'ma***@x.com.br'),
        ('sem-arroba', '***'),
        ('', ''),
        (None, ''),
    ])
    def test_email(self, entrada, esperado):
        assert mascarar_email(entrada) == esperado

    @pytest.mark.parametrize('entrada,esperado', [
        ('+5531998761234', '(31) 9****-1234'),
        ('(31) 99876-1234', '(31) 9****-1234'),
        ('31998761234', '(31) 9****-1234'),
        ('whatsapp:+5531998761234', '(31) 9****-1234'),
        ('553198761234', '(31) ****-1234'),
        ('3132221234', '(31) ****-1234'),
        ('+447911123456', '***3456'),
        ('123', '***'),
        ('', ''),
        (None, ''),
    ])
    def test_telefone(self, entrada, esperado):
        assert mascarar_telefone(entrada) == esperado

    def test_por_canal(self):
        assert mascarar_destinatario('EMAIL', EMAIL_REAL) == 'jo***@exemplo.com.br'
        assert mascarar_destinatario(TipoNotificacao.SMS, FONE_REAL) == '(31) 9****-1234'
        assert mascarar_destinatario('WHATSAPP', f'whatsapp:{FONE_REAL}') == '(31) 9****-1234'

    def test_log_traz_original_mascarado_e_destino_efetivo(self, modo_teste_com_destino, caplog):
        with caplog.at_level(logging.WARNING, logger='notificacoes.modo_teste'):
            resolver_destino('EMAIL', EMAIL_REAL)
            resolver_destino('SMS', FONE_REAL)
        texto = caplog.text
        assert 'jo***@exemplo.com.br' in texto and EMAIL_TESTE in texto
        assert '(31) 9****-1234' in texto and FONE_TESTE in texto
        assert EMAIL_REAL not in texto
        assert FONE_REAL not in texto and '98761234' not in texto

    def test_log_de_bloqueio_mascara_o_original(self, modo_teste_sem_destino, caplog):
        with caplog.at_level(logging.WARNING, logger='notificacoes.modo_teste'):
            with pytest.raises(EnvioBloqueadoModoTeste) as exc:
                resolver_destino('EMAIL', EMAIL_REAL)
        assert 'jo***@exemplo.com.br' in str(exc.value)
        assert EMAIL_REAL not in str(exc.value)
        assert EMAIL_REAL not in caplog.text


# =============================================================================
# Configuração: ambiente, padrão seguro, banco não sobrescreve
# =============================================================================

class TestConfiguracao:

    def test_sem_variavel_o_padrao_e_modo_teste_ligado(self, settings):
        del settings.TEST_MODE
        assert modo_teste_ativo() is True

    def test_settings_le_do_ambiente_com_padrao_true(self):
        from pathlib import Path
        import gestao_contrato.settings as mod
        fonte = Path(mod.__file__).read_text(encoding='utf-8')
        assert "TEST_MODE = config('TEST_MODE', default=True, cast=bool)" in fonte
        assert "TEST_RECIPIENT_EMAIL = config('TEST_RECIPIENT_EMAIL', default='')" in fonte
        assert "TEST_RECIPIENT_PHONE = config('TEST_RECIPIENT_PHONE', default='')" in fonte

    @pytest.mark.django_db
    def test_parametro_do_banco_nao_desliga_o_modo_teste(self, settings):
        from core.models import ParametroSistema
        from core.parametros import _aplicar_parametros, get_param, invalidar_cache
        settings.TEST_MODE = True
        settings.TEST_RECIPIENT_EMAIL = EMAIL_TESTE
        p_modo = ParametroSistema.objects.create(
            chave='TEST_MODE', valor='False', tipo='bool', grupo='teste')
        p_email = ParametroSistema.objects.create(
            chave='TEST_RECIPIENT_EMAIL', valor=EMAIL_REAL, tipo='str', grupo='teste')
        invalidar_cache()

        _aplicar_parametros({'TEST_MODE': p_modo, 'TEST_RECIPIENT_EMAIL': p_email})

        assert settings.TEST_MODE is True
        assert settings.TEST_RECIPIENT_EMAIL == EMAIL_TESTE
        assert get_param('TEST_MODE') is True
        invalidar_cache()

    @pytest.mark.django_db
    def test_email_backend_do_banco_vira_backend_real(self, settings):
        from core.models import ParametroSistema
        from core.parametros import _aplicar_parametros
        settings.EMAIL_BACKEND = BACKEND_MODO_TESTE
        p = ParametroSistema.objects.create(
            chave='EMAIL_BACKEND', valor='django.core.mail.backends.smtp.EmailBackend',
            tipo='str', grupo='email')
        _aplicar_parametros({'EMAIL_BACKEND': p})
        assert settings.EMAIL_BACKEND == BACKEND_MODO_TESTE
        assert settings.EMAIL_BACKEND_REAL == 'django.core.mail.backends.smtp.EmailBackend'

    def test_sync_do_env_nao_grava_modo_teste_no_banco(self):
        from core.management.commands.sync_params_from_env import PARAMETROS
        chaves = {p[0] for p in PARAMETROS}
        assert not chaves & {'TEST_MODE', 'TEST_RECIPIENT_EMAIL', 'TEST_RECIPIENT_PHONE'}


# =============================================================================
# Modo ligado com destino configurado
# =============================================================================

@pytest.mark.django_db
class TestModoLigadoComDestino:

    def test_email_vai_so_para_o_destino_de_teste(self, modo_teste_com_destino):
        ServicoEmail.enviar(EMAIL_REAL, 'Assunto', 'Corpo')
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == [EMAIL_TESTE]

    def test_sms_vai_so_para_o_telefone_de_teste(self, modo_teste_com_destino, twilio):
        ServicoSMS.enviar(FONE_REAL, 'Oi')
        assert twilio.messages.create.call_args.kwargs['to'] == FONE_TESTE

    def test_whatsapp_vai_so_para_o_telefone_de_teste(self, modo_teste_com_destino, twilio):
        ServicoWhatsApp.enviar(f'whatsapp:{FONE_REAL}', 'Oi')
        assert twilio.messages.create.call_args.kwargs['to'] == f'whatsapp:{FONE_TESTE}'

    def test_fila_registra_original_e_destino_efetivo(self, modo_teste_com_destino, notificacao_factory):
        from core.tasks import processar_fila_notificacoes
        notif = notificacao_factory(destinatario=EMAIL_REAL, mensagem='Texto simples')
        processar_fila_notificacoes()
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.ENVIADA
        assert notif.destinatario == EMAIL_REAL
        assert notif.modo_teste is True
        assert notif.destino_efetivo == EMAIL_TESTE
        assert mail.outbox[0].to == [EMAIL_TESTE]

    def test_fila_boleto_html_tambem_e_redirecionado(self, modo_teste_com_destino, notificacao_factory):
        """Bug da conferência (HU-20): o e-mail HTML do boleto na fila ignorava o TEST_MODE."""
        from core.tasks import processar_fila_notificacoes
        notif = notificacao_factory(destinatario=EMAIL_REAL, mensagem='<p>Seu boleto</p>')
        processar_fila_notificacoes()
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.ENVIADA
        assert [m.to for m in mail.outbox] == [[EMAIL_TESTE]]

    def test_bot_whatsapp_responde_so_ao_telefone_de_teste(self, modo_teste_com_destino):
        """Bug da conferência (HU-20): a resposta do bot ignorava o TEST_MODE."""
        from notificacoes.whatsapp_bot import WhatsAppBotService
        config = MagicMock(provedor='EVOLUTION')
        with patch.object(ServicoWhatsApp, '_enviar_evolution') as envio:
            WhatsAppBotService._responder(MagicMock(), '5531998761234', 'Olá', config)
        assert envio.call_args[0][0] == FONE_TESTE

    def test_bot_whatsapp_pdf_vai_so_ao_telefone_de_teste(self, modo_teste_com_destino):
        from notificacoes.whatsapp_bot import WhatsAppBotService
        config = MagicMock(provedor='EVOLUTION', api_url='http://evo', api_key='k', instancia='i')
        resp = MagicMock()
        resp.__enter__.return_value.read.return_value = b'{}'
        with patch('notificacoes.whatsapp_bot.urllib.request.urlopen', return_value=resp) as url:
            WhatsAppBotService._enviar_pdf(MagicMock(), '5531998761234', b'%PDF', 'b.pdf', config)
        payload = json.loads(url.call_args[0][0].data)
        assert payload['number'] == '5531900000000'

    def test_send_mail_qualquer_vai_so_ao_destino_de_teste(self, modo_teste_com_destino, backend_modo_teste):
        """Envios fora de ServicoEmail (portal, relatórios) passam pelo backend."""
        msg = EmailMessage('A', 'B', to=[EMAIL_REAL], cc=['outro@exemplo.com.br'],
                           bcc=['oculto@exemplo.com.br'])
        msg.send()
        assert len(mail.outbox) == 1
        enviado = mail.outbox[0]
        assert enviado.to == [EMAIL_TESTE]
        assert enviado.cc == [] and enviado.bcc == []
        original = enviado.extra_headers['X-Modo-Teste-Destinatario-Original']
        assert 'jo***@exemplo.com.br' in original
        assert EMAIL_REAL not in original


# =============================================================================
# Modo ligado sem destino de teste: bloqueia e registra
# =============================================================================

@pytest.mark.django_db
class TestModoLigadoSemDestino:

    def test_email_bloqueado(self, modo_teste_sem_destino):
        with pytest.raises(EnvioBloqueadoModoTeste):
            ServicoEmail.enviar(EMAIL_REAL, 'Assunto', 'Corpo')
        assert mail.outbox == []

    def test_sms_bloqueado(self, modo_teste_sem_destino, twilio):
        with pytest.raises(EnvioBloqueadoModoTeste):
            ServicoSMS.enviar(FONE_REAL, 'Oi')
        twilio.messages.create.assert_not_called()

    def test_whatsapp_bloqueado(self, modo_teste_sem_destino, twilio):
        with pytest.raises(EnvioBloqueadoModoTeste):
            ServicoWhatsApp.enviar(FONE_REAL, 'Oi')
        twilio.messages.create.assert_not_called()

    def test_so_o_canal_sem_destino_e_bloqueado(self, settings, twilio):
        settings.TEST_MODE = True
        settings.TEST_RECIPIENT_EMAIL = EMAIL_TESTE
        settings.TEST_RECIPIENT_PHONE = ''
        ServicoEmail.enviar(EMAIL_REAL, 'A', 'B')
        with pytest.raises(EnvioBloqueadoModoTeste):
            ServicoSMS.enviar(FONE_REAL, 'Oi')
        assert mail.outbox[0].to == [EMAIL_TESTE]

    def test_enviar_notificacao_propaga_o_bloqueio(self, modo_teste_sem_destino):
        with pytest.raises(EnvioBloqueadoModoTeste):
            enviar_notificacao(TipoNotificacao.EMAIL, EMAIL_REAL, 'A', 'B')

    def test_fila_marca_bloqueada_sem_retry(self, modo_teste_sem_destino, notificacao_factory):
        from core.tasks import processar_fila_notificacoes
        notif = notificacao_factory(destinatario=EMAIL_REAL, mensagem='<p>boleto</p>')
        processar_fila_notificacoes()
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.BLOQUEADA
        assert notif.modo_teste is True
        assert notif.destino_efetivo == ''
        assert notif.tentativas == 0
        assert 'jo***@exemplo.com.br' in notif.erro_mensagem
        assert EMAIL_REAL not in notif.erro_mensagem
        assert mail.outbox == []
        # Rodar de novo não tenta: já não está PENDENTE
        processar_fila_notificacoes()
        assert mail.outbox == []

    def test_task_celery_conta_bloqueadas(self, modo_teste_sem_destino, notificacao_factory):
        from notificacoes.tasks import processar_notificacoes_pendentes
        notif = notificacao_factory(destinatario=EMAIL_REAL)
        resultado = processar_notificacoes_pendentes()
        notif.refresh_from_db()
        assert resultado['bloqueadas'] == 1 and resultado['erros'] == 0
        assert notif.status == StatusNotificacao.BLOQUEADA

    def test_reenvio_bloqueado(self, modo_teste_sem_destino, notificacao_factory):
        from notificacoes.tasks import reenviar_notificacao
        notif = notificacao_factory(destinatario=EMAIL_REAL, status=StatusNotificacao.ERRO)
        assert reenviar_notificacao(notif.pk) is False
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.BLOQUEADA

    def test_regua_marca_bloqueada(self, modo_teste_sem_destino, parcela_factory,
                                   regra_notificacao_factory):
        from datetime import date, timedelta
        from core.tasks import TaskResult, _processar_regra
        regra = regra_notificacao_factory(dias_offset=3)
        parcela = parcela_factory(data_vencimento=date.today() + timedelta(days=3))
        comprador = parcela.contrato.comprador
        comprador.email = EMAIL_REAL
        comprador.notificar_email = True
        comprador.save()

        _processar_regra(regra, TaskResult('t'))

        notif = Notificacao.objects.get(parcela=parcela)
        assert notif.status == StatusNotificacao.BLOQUEADA
        assert notif.destinatario == EMAIL_REAL
        assert mail.outbox == []

    def test_view_whatsapp_registra_bloqueio(self, modo_teste_sem_destino, twilio,
                                             client_admin, parcela_factory):
        from core.hashids_utils import encode_id
        parcela = parcela_factory()
        url = reverse('financeiro:boleto_whatsapp', kwargs={'hid': encode_id(parcela.pk)})
        with patch('financeiro.views.Parcela.tem_boleto',
                   new_callable=lambda: property(lambda self: True)):
            resp = client_admin.post(url, data=json.dumps({'telefone': FONE_REAL}),
                                     content_type='application/json')
        assert resp.status_code == 409
        dados = resp.json()
        assert dados['sucesso'] is False and dados['bloqueado'] is True
        assert 'modo de teste' in dados['erro']
        twilio.messages.create.assert_not_called()
        notif = Notificacao.objects.get(parcela=parcela)
        assert notif.status == StatusNotificacao.BLOQUEADA
        assert notif.modo_teste is True

    def test_bot_nao_responde(self, modo_teste_sem_destino):
        from notificacoes.whatsapp_bot import WhatsAppBotService
        config = MagicMock(provedor='EVOLUTION', api_url='http://evo', api_key='k', instancia='i')
        with patch.object(ServicoWhatsApp, '_enviar_evolution') as envio, \
                patch('notificacoes.whatsapp_bot.urllib.request.urlopen') as url:
            WhatsAppBotService._responder(MagicMock(), '5531998761234', 'Olá', config)
            WhatsAppBotService._enviar_pdf(MagicMock(), '5531998761234', b'%PDF', 'b.pdf', config)
        envio.assert_not_called()
        url.assert_not_called()

    def test_send_mail_qualquer_e_descartado(self, modo_teste_sem_destino, backend_modo_teste, caplog):
        with caplog.at_level(logging.WARNING, logger='notificacoes.modo_teste'):
            enviados = send_mail('A', 'B', None, [EMAIL_REAL])
        assert enviados == 0
        assert mail.outbox == []
        assert 'bloqueado' in caplog.text
        assert 'jo***@exemplo.com.br' in caplog.text


# =============================================================================
# Modo desligado: destinatário real
# =============================================================================

@pytest.mark.django_db
class TestModoDesligado:

    @pytest.fixture(autouse=True)
    def _desligado(self, settings):
        settings.TEST_MODE = False
        settings.TEST_RECIPIENT_EMAIL = EMAIL_TESTE
        settings.TEST_RECIPIENT_PHONE = FONE_TESTE

    def test_email_vai_ao_destinatario_real(self):
        ServicoEmail.enviar(EMAIL_REAL, 'A', 'B')
        assert mail.outbox[0].to == [EMAIL_REAL]

    def test_sms_vai_ao_destinatario_real(self, twilio):
        ServicoSMS.enviar(FONE_REAL, 'Oi')
        assert twilio.messages.create.call_args.kwargs['to'] == FONE_REAL

    def test_registro_sem_modo_teste(self, notificacao_factory):
        from core.tasks import processar_fila_notificacoes
        notif = notificacao_factory(destinatario=EMAIL_REAL, mensagem='Texto')
        processar_fila_notificacoes()
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.ENVIADA
        assert notif.modo_teste is False
        assert notif.destino_efetivo == EMAIL_REAL

    def test_backend_repassa_sem_mudar(self, backend_modo_teste):
        EmailMessage('A', 'B', to=[EMAIL_REAL], cc=['outro@exemplo.com.br']).send()
        enviado = mail.outbox[0]
        assert enviado.to == [EMAIL_REAL]
        assert enviado.cc == ['outro@exemplo.com.br']
        assert 'X-Modo-Teste-Destinatario-Original' not in enviado.extra_headers


# =============================================================================
# Faixa nas telas internas
# =============================================================================

@pytest.mark.django_db
class TestFaixaModoTeste:

    def _pagina(self, client_admin):
        resp = client_admin.get(reverse('core:dashboard'))
        assert resp.status_code == 200
        return resp.content.decode()

    def test_faixa_aparece_com_modo_teste(self, client_admin, modo_teste_com_destino):
        html = self._pagina(client_admin)
        assert 'id="faixa-modo-teste"' in html
        assert 'Ambiente de teste.' in html
        assert 'Nenhuma notificação vai para compradores' in html
        assert 'ca***@exemplo.com.br' in html
        assert '(31) 9****-0000' in html
        assert EMAIL_TESTE not in html

    def test_faixa_avisa_bloqueio_sem_destino(self, client_admin, modo_teste_sem_destino):
        html = self._pagina(client_admin)
        assert 'id="faixa-modo-teste"' in html
        assert 'falta o e-mail de teste' in html
        assert 'falta o telefone de teste' in html

    def test_sem_faixa_com_modo_teste_desligado(self, client_admin, settings):
        settings.TEST_MODE = False
        html = self._pagina(client_admin)
        assert 'faixa-modo-teste' not in html.split('</head>')[1]
