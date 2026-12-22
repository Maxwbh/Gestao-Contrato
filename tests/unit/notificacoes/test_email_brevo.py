"""Backend de e-mail pela API HTTPS do Brevo (Render Free bloqueia SMTP)."""
import base64
import json
import logging

import pytest
import requests
from django.core import mail
from django.core.mail import EmailMessage, EmailMultiAlternatives, get_connection, send_mail

from notificacoes.email_brevo import (
    URL_API, BrevoEmailBackend, ErroEnvioBrevo, montar_payload,
)

BACKEND = 'notificacoes.email_brevo.BrevoEmailBackend'


@pytest.fixture
def brevo(settings):
    settings.BREVO_API_KEY = 'xkeysib-teste-123'
    settings.DEFAULT_FROM_EMAIL = 'Gestão <remetente@example.com>'
    settings.EMAIL_TIMEOUT = 7
    return settings


def _corpo(requisicao):
    return json.loads(requisicao.body)


class TestPayload:

    def test_texto_simples(self, brevo):
        msg = EmailMessage('Assunto', 'Corpo', None, ['Ana Lima <ana@example.com>'],
                           cc=['c@example.com'], bcc=['b@example.com'],
                           reply_to=['resp@example.com'])
        p = montar_payload(msg)
        assert p['sender'] == {'email': 'remetente@example.com', 'name': 'Gestão'}
        assert p['to'] == [{'email': 'ana@example.com', 'name': 'Ana Lima'}]
        assert p['cc'] == [{'email': 'c@example.com'}]
        assert p['bcc'] == [{'email': 'b@example.com'}]
        assert p['replyTo'] == {'email': 'resp@example.com'}
        assert p['subject'] == 'Assunto'
        assert p['textContent'] == 'Corpo'
        assert 'htmlContent' not in p

    def test_html_alternativo_vai_como_html(self, brevo):
        msg = EmailMultiAlternatives('A', 'texto', 'x@example.com', ['y@example.com'])
        msg.attach_alternative('<p>html</p>', 'text/html')
        p = montar_payload(msg)
        assert p['htmlContent'] == '<p>html</p>'
        assert 'textContent' not in p

    def test_cabecalhos_padrao_descartados_e_x_mantidos(self, brevo):
        msg = EmailMessage('A', 'b', 'x@example.com', ['y@example.com'], headers={
            'Message-ID': '<1@gestao-contrato>', 'Return-Path': 'bounce@example.com',
            'Errors-To': 'bounce@example.com',
            'X-Modo-Teste-Destinatario-Original': 'jo***@example.com',
        })
        p = montar_payload(msg)
        assert p['headers'] == {'X-Modo-Teste-Destinatario-Original': 'jo***@example.com'}

    def test_anexo_pdf_em_base64(self, brevo):
        msg = EmailMessage('A', 'b', 'x@example.com', ['y@example.com'])
        msg.attach('boleto.pdf', b'%PDF-1.4 teste', 'application/pdf')
        p = montar_payload(msg)
        assert p['attachment'] == [{
            'name': 'boleto.pdf',
            'content': base64.b64encode(b'%PDF-1.4 teste').decode(),
        }]


class TestEnvio:

    def test_envia_com_chave_no_cabecalho_e_timeout(self, brevo, requests_mock):
        requests_mock.post(URL_API, status_code=201, json={'messageId': '<abc@relay>'})
        msg = EmailMessage('A', 'b', None, ['y@example.com'])
        enviados = BrevoEmailBackend().send_messages([msg])
        assert enviados == 1
        req = requests_mock.last_request
        assert req.headers['api-key'] == 'xkeysib-teste-123'
        assert req.timeout == 7
        assert req.verify is not False  # TLS sempre verificado
        assert _corpo(req)['to'] == [{'email': 'y@example.com'}]
        assert msg.brevo_message_id == '<abc@relay>'

    def test_erro_da_api_vira_excecao_sem_a_chave(self, brevo, requests_mock):
        requests_mock.post(URL_API, status_code=401,
                           json={'code': 'unauthorized', 'message': 'Key not found'})
        with pytest.raises(ErroEnvioBrevo) as exc:
            BrevoEmailBackend().send_messages([EmailMessage('A', 'b', None, ['y@example.com'])])
        assert 'HTTP 401' in str(exc.value)
        assert 'unauthorized' in str(exc.value)
        assert 'xkeysib' not in str(exc.value)

    def test_falha_de_rede_vira_excecao(self, brevo, requests_mock):
        requests_mock.post(URL_API, exc=requests.ConnectTimeout)
        with pytest.raises(ErroEnvioBrevo, match='inacessível'):
            BrevoEmailBackend().send_messages([EmailMessage('A', 'b', None, ['y@example.com'])])

    def test_fail_silently_conta_so_os_enviados(self, brevo, requests_mock):
        requests_mock.post(URL_API, [
            {'status_code': 400, 'json': {'code': 'invalid_parameter', 'message': 'x'}},
            {'status_code': 201, 'json': {'messageId': '<2@relay>'}},
        ])
        msgs = [EmailMessage('A', 'b', None, ['y@example.com']),
                EmailMessage('B', 'b', None, ['z@example.com'])]
        assert BrevoEmailBackend(fail_silently=True).send_messages(msgs) == 1

    def test_sem_chave_nao_chama_a_api(self, settings, requests_mock):
        settings.BREVO_API_KEY = ''
        with pytest.raises(ErroEnvioBrevo, match='BREVO_API_KEY'):
            BrevoEmailBackend().send_messages([EmailMessage('A', 'b', 'x@example.com', ['y@example.com'])])
        assert BrevoEmailBackend(fail_silently=True).send_messages(
            [EmailMessage('A', 'b', 'x@example.com', ['y@example.com'])]) == 0
        assert not requests_mock.called

    def test_send_mail_pelo_modo_teste_redireciona(self, brevo, requests_mock):
        """O backend do modo de teste continua na frente do Brevo."""
        brevo.EMAIL_BACKEND = 'notificacoes.email_backend.ModoTesteEmailBackend'
        brevo.EMAIL_BACKEND_REAL = BACKEND
        brevo.TEST_MODE = True
        brevo.TEST_RECIPIENT_EMAIL = 'teste@example.com'
        requests_mock.post(URL_API, status_code=201, json={'messageId': '<3@relay>'})
        assert send_mail('A', 'b', None, ['comprador@example.com']) == 1
        corpo = _corpo(requests_mock.last_request)
        assert corpo['to'] == [{'email': 'teste@example.com'}]
        assert 'X-Modo-Teste-Destinatario-Original' in corpo['headers']

    def test_get_connection_aceita_o_caminho(self, brevo):
        assert isinstance(get_connection(BACKEND), BrevoEmailBackend)


class TestServicoEmailComConfiguracao:

    def test_configuracao_ativa_usa_o_backend_por_api(self, brevo, requests_mock, db):
        from notificacoes.models import ConfiguracaoEmail
        from notificacoes.services import ServicoEmail
        brevo.EMAIL_BACKEND = 'notificacoes.email_backend.ModoTesteEmailBackend'
        brevo.EMAIL_BACKEND_REAL = BACKEND
        brevo.TEST_MODE = False
        ConfiguracaoEmail.objects.create(
            nome='Zoho', host='smtp.zoho.com', porta=465, usuario='u', senha='s',
            usar_tls=False, usar_ssl=True, email_remetente='cobranca@example.com',
            nome_remetente='Cobrança', ativo=True)
        requests_mock.post(URL_API, status_code=201, json={'messageId': '<4@relay>'})
        ok, _ = ServicoEmail.enviar('comprador@example.com', 'Assunto', 'Mensagem')
        assert ok
        corpo = _corpo(requests_mock.last_request)
        assert corpo['sender'] == {'email': 'cobranca@example.com', 'name': 'Cobrança'}


class TestPortalRegistraFalha:

    def test_falha_de_envio_fica_no_log(self, settings, caplog):
        from portal_comprador import seguranca
        settings.EMAIL_BACKEND = BACKEND
        settings.BREVO_API_KEY = ''
        with caplog.at_level(logging.ERROR):
            seguranca._enviar('Confirme sua conta', 'corpo', 'ana@example.com')
        assert 'falha ao enviar e-mail' in caplog.text
        assert 'ana@example.com' not in caplog.text
        assert len(mail.outbox) == 0
