"""
Serviços para envio de notificações

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
"""
import logging
from uuid import uuid4
from django.conf import settings
from twilio.rest import Client
from .models import (
    ConfiguracaoEmail, ConfiguracaoSMS, ConfiguracaoWhatsApp,
    TipoNotificacao
)
from .modo_teste import (
    CANAL_EMAIL, CANAL_SMS, CANAL_WHATSAPP, EnvioBloqueadoModoTeste,
    resolver_destino,
)

logger = logging.getLogger(__name__)


# =============================================================================
# SAFEGUARD DE AMBIENTE DE TESTE (D01 — ver notificacoes/modo_teste.py)
# =============================================================================

def _backend_real_por_api() -> bool:
    """True quando o backend real de e-mail envia por API HTTPS (Brevo)."""
    backend = getattr(settings, 'EMAIL_BACKEND', '') or ''
    if backend == 'notificacoes.email_backend.ModoTesteEmailBackend':
        backend = getattr(settings, 'EMAIL_BACKEND_REAL', '') or ''
    return backend == 'notificacoes.email_brevo.BrevoEmailBackend'


def _destinatario_email_teste(destinatario_real: str) -> str:
    """
    Destino efetivo de um e-mail. Em modo de teste, o TEST_RECIPIENT_EMAIL;
    sem ele, levanta EnvioBloqueadoModoTeste (nunca o destinatário real).
    """
    return resolver_destino(CANAL_EMAIL, destinatario_real)


def _destinatario_telefone_teste(destinatario_real: str, canal: str = CANAL_SMS) -> str:
    """
    Destino efetivo de SMS/WhatsApp. Em modo de teste, o TEST_RECIPIENT_PHONE;
    sem ele, levanta EnvioBloqueadoModoTeste (nunca o destinatário real).
    """
    return resolver_destino(canal, destinatario_real)


class ServicoEmail:
    """Serviço para envio de e-mails"""

    @staticmethod
    def enviar(destinatario, assunto, mensagem, html_message=None):
        """
        Envia um e-mail com suporte a versão HTML alternativa.

        Args:
            html_message: HTML opcional; quando fornecido, envia multipart/alternative.

        Returns:
            tuple[bool, str]: (True, message_id) em caso de sucesso; raise em caso de falha.
        """
        try:
            from django.core.mail import EmailMultiAlternatives, get_connection

            destinatario = _destinatario_email_teste(destinatario)

            message_id = f"<{uuid4()}@gestao-contrato>"

            headers = {'Message-ID': message_id}
            bounce_addr = getattr(settings, 'BOUNCE_EMAIL_ADDRESS', '')
            if bounce_addr:
                headers['Return-Path'] = bounce_addr
                headers['Errors-To'] = bounce_addr

            config = ConfiguracaoEmail.objects.filter(ativo=True).first()

            if not config:
                connection = None
                from_email = settings.DEFAULT_FROM_EMAIL
            elif _backend_real_por_api():
                # Envio por API HTTPS (ex.: Brevo no Render Free, onde o SMTP
                # é bloqueado): usa o backend configurado e só o remetente
                # da configuração; host/porta/senha SMTP não se aplicam.
                connection = None
                from_email = f"{config.nome_remetente} <{config.email_remetente}>"
            else:
                connection = get_connection(
                    backend='django.core.mail.backends.smtp.EmailBackend',
                    host=config.host,
                    port=config.porta,
                    username=config.usuario,
                    password=config.senha,
                    use_tls=config.usar_tls,
                    use_ssl=config.usar_ssl,
                )
                from_email = f"{config.nome_remetente} <{config.email_remetente}>"

            email = EmailMultiAlternatives(
                subject=assunto,
                body=mensagem,
                from_email=from_email,
                to=[destinatario],
                connection=connection,
                headers=headers,
            )
            if html_message:
                email.attach_alternative(html_message, 'text/html')
            email.send(fail_silently=False)

            logger.info("E-mail enviado com sucesso para %s (id=%s)", destinatario, message_id)
            return True, message_id

        except EnvioBloqueadoModoTeste:
            raise
        except Exception as e:
            logger.exception("Erro ao enviar e-mail para %s: %s", destinatario, e)
            raise


class ServicoSMS:
    """Serviço para envio de SMS"""

    @staticmethod
    def enviar(destinatario, mensagem):
        """
        Envia um SMS via Twilio.

        Returns:
            tuple[bool, str]: (True, twilio_sid) em caso de sucesso; raise em caso de falha.
        """
        try:
            # Safeguard: em TEST_MODE redireciona para telefone de teste
            destinatario = _destinatario_telefone_teste(destinatario)

            # Buscar configuração ativa
            config = ConfiguracaoSMS.objects.filter(ativo=True).first()

            if not config:
                # Tentar usar configurações do settings
                account_sid = settings.TWILIO_ACCOUNT_SID
                auth_token = settings.TWILIO_AUTH_TOKEN
                numero_remetente = settings.TWILIO_PHONE_NUMBER

                if not all([account_sid, auth_token, numero_remetente]):
                    raise ValueError("Configuração de SMS não encontrada")
            else:
                account_sid = config.account_sid
                auth_token = config.auth_token
                numero_remetente = config.numero_remetente

            # Enviar via Twilio
            client = Client(account_sid, auth_token)

            kwargs = {
                'body': mensagem,
                'from_': numero_remetente,
                'to': destinatario,
            }
            # Registrar callback de status se configurado (para rastreamento de entrega)
            status_callback = getattr(settings, 'TWILIO_STATUS_CALLBACK_URL', '')
            if status_callback:
                kwargs['status_callback'] = status_callback

            message = client.messages.create(**kwargs)

            logger.info("SMS enviado para %s. SID: %s", destinatario, message.sid)
            return True, message.sid

        except EnvioBloqueadoModoTeste:
            raise
        except Exception as e:
            logger.exception("Erro ao enviar SMS para %s: %s", destinatario, e)
            raise


class ServicoWhatsApp:
    """Serviço para envio de mensagens via WhatsApp (Twilio, Meta, Evolution API, Z-API)"""

    @staticmethod
    def enviar(destinatario, mensagem):
        """
        Envia mensagem via WhatsApp usando o provedor configurado.

        Args:
            destinatario (str): Número do destinatário (com ou sem prefixo whatsapp:).
                                Evolution/Z-API: somente dígitos ou +55... aceitos.
            mensagem (str): Texto da mensagem.

        Returns:
            bool: True se enviado com sucesso.
        """
        try:
            # Safeguard: em TEST_MODE redireciona para telefone de teste
            destinatario = _destinatario_telefone_teste(destinatario, CANAL_WHATSAPP)

            config = ConfiguracaoWhatsApp.objects.filter(ativo=True).first()

            if not config:
                # Fallback para Twilio via settings
                return ServicoWhatsApp._enviar_twilio(
                    destinatario, mensagem,
                    account_sid=getattr(settings, 'TWILIO_ACCOUNT_SID', ''),
                    auth_token=getattr(settings, 'TWILIO_AUTH_TOKEN', ''),
                    numero_remetente=getattr(settings, 'TWILIO_WHATSAPP_NUMBER', ''),
                )

            provedor = config.provedor

            if provedor == 'TWILIO':
                return ServicoWhatsApp._enviar_twilio(
                    destinatario, mensagem,
                    account_sid=config.account_sid,
                    auth_token=config.auth_token,
                    numero_remetente=config.numero_remetente,
                )
            elif provedor == 'META':
                return ServicoWhatsApp._enviar_meta(destinatario, mensagem, config)
            elif provedor == 'EVOLUTION':
                return ServicoWhatsApp._enviar_evolution(destinatario, mensagem, config)
            elif provedor == 'ZAPI':
                return ServicoWhatsApp._enviar_zapi(destinatario, mensagem, config)
            elif provedor == 'BSP':
                return ServicoWhatsApp._enviar_bsp(destinatario, mensagem, config)
            else:
                raise ValueError(f"Provedor WhatsApp desconhecido: {provedor}")

        except EnvioBloqueadoModoTeste:
            raise
        except Exception as e:
            logger.exception("Erro ao enviar WhatsApp para %s: %s", destinatario, e)
            raise

    @staticmethod
    def enviar_interativo(destinatario, interativo):
        """
        W-06 — Envia mensagem WhatsApp com botões interativos (Evolution Baileys).

        Args:
            destinatario (str): Número do destinatário.
            interativo (dict): Payload com schema:
                {"title": str, "body": str, "footer": str,
                 "buttons": [{"id": str, "title": str}, ...]}  # máx. 3 botões
        Returns:
            bool: True se enviado com sucesso. Retorna False (sem exceção) se
                  o provedor não suportar mensagens interativas (Cloud API / Meta / Twilio)
                  — chamador deve fazer fallback para envio de texto plano.
        """
        try:
            destinatario = _destinatario_telefone_teste(destinatario, CANAL_WHATSAPP)
            config = ConfiguracaoWhatsApp.objects.filter(ativo=True).first()
            if not config or config.provedor != 'EVOLUTION':
                return False
            modo = getattr(config, 'modo_evolution', 'BAILEYS') or 'BAILEYS'
            if modo != 'BAILEYS':
                return False
            return ServicoWhatsApp._enviar_evolution_interativo(destinatario, interativo, config)
        except EnvioBloqueadoModoTeste:
            raise
        except Exception as e:
            logger.exception("Erro ao enviar WhatsApp interativo para %s: %s", destinatario, e)
            raise

    @staticmethod
    def _enviar_evolution_interativo(destinatario, interativo, config):
        """
        W-06 — Evolution API v2 Baileys: POST /message/sendButtons/{instancia}.

        Converte o schema interno {title, body, footer, buttons[{id, title}]}
        para o formato esperado pela Evolution API.
        """
        import urllib.request
        import urllib.error
        import json as _json

        if not all([config.api_url, config.api_key, config.instancia]):
            raise ValueError("Evolution API (Baileys interativo): api_url, api_key e instancia são obrigatórios")

        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
        botoes = interativo.get('buttons', [])[:3]  # máx. 3 botões

        payload = {
            "number": numero,
            "title": interativo.get('title', ''),
            "description": interativo.get('body', ''),
            "footer": interativo.get('footer', ''),
            "buttons": [
                {"buttonId": b.get('id', str(i)), "buttonText": {"displayText": b.get('title', '')}, "type": 1}
                for i, b in enumerate(botoes)
            ],
            "delay": 1200,
        }

        url = f"{config.api_url.rstrip('/')}/message/sendButtons/{config.instancia}"
        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "apikey": config.api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = _json.loads(resp.read())
        except urllib.error.HTTPError as e:
            err_body = e.read().decode('utf-8', errors='replace')
            raise ValueError(f"Evolution API sendButtons HTTP {e.code}: {err_body}") from e

        logger.info("WhatsApp interativo (Evolution/Baileys) enviado para %s. key.id=%s",
                    numero, body.get('key', {}).get('id', ''))
        return True

    @staticmethod
    def _normalizar_numero(numero):
        """Remove tudo exceto dígitos e o '+' inicial."""
        import re
        # Remove prefixo whatsapp: se presente
        numero = re.sub(r'^whatsapp:', '', numero.strip())
        return numero

    @staticmethod
    def _enviar_twilio(destinatario, mensagem, account_sid, auth_token, numero_remetente):
        if not all([account_sid, auth_token, numero_remetente]):
            raise ValueError("Configuração Twilio incompleta (account_sid/auth_token/numero_remetente)")

        if not destinatario.startswith('whatsapp:'):
            destinatario = f'whatsapp:{destinatario}'
        if not numero_remetente.startswith('whatsapp:'):
            numero_remetente = f'whatsapp:{numero_remetente}'

        client = Client(account_sid, auth_token)

        kwargs = {'body': mensagem, 'from_': numero_remetente, 'to': destinatario}
        status_callback = getattr(settings, 'TWILIO_STATUS_CALLBACK_URL', '')
        if status_callback:
            kwargs['status_callback'] = status_callback

        message = client.messages.create(**kwargs)
        logger.info("WhatsApp (Twilio) enviado para %s. SID: %s", destinatario, message.sid)
        return True, message.sid

    @staticmethod
    def _enviar_meta(destinatario, mensagem, config):
        """Meta (Cloud API) — envia texto simples via /messages."""
        import urllib.request
        import json as _json
        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
        payload = {
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "text",
            "text": {"body": mensagem},
        }
        url = f"{config.api_url.rstrip('/')}/messages"
        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = _json.loads(resp.read())
        logger.info("WhatsApp (Meta) enviado para %s. Response: %s", numero, body)
        # Extrair ID da mensagem Meta (messages[0].id)
        ext_id = ''
        try:
            ext_id = body.get('messages', [{}])[0].get('id', '')
        except Exception:
            pass
        return True, ext_id

    @staticmethod
    def _enviar_evolution(destinatario, mensagem, config):
        """
        Evolution API v2 — dois modos (W-03):
          BAILEYS   (padrão): POST /message/sendText/{instancia}
          CLOUD_API          : POST /message/sendText/{instancia}
                               com phone_number_id + meta_access_token no payload
        Headers: apikey: <config.api_key>
        """
        import urllib.request
        import urllib.error
        import json as _json
        import re as _re

        modo = getattr(config, 'modo_evolution', 'BAILEYS') or 'BAILEYS'

        if modo == 'CLOUD_API':
            return ServicoWhatsApp._enviar_evolution_cloud_api(destinatario, mensagem, config)

        if not all([config.api_url, config.api_key, config.instancia]):
            raise ValueError("Evolution API (Baileys): api_url, api_key e instancia são obrigatórios")

        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
        tem_url = bool(_re.search(r'https?://', mensagem))

        url = f"{config.api_url.rstrip('/')}/message/sendText/{config.instancia}"
        payload = {
            "number": numero,
            "text": mensagem,
            "delay": 1200,
            "linkPreview": tem_url,
        }
        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "apikey": config.api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = _json.loads(resp.read())
        except urllib.error.HTTPError as e:
            err_body = e.read().decode('utf-8', errors='replace')
            raise ValueError(f"Evolution API HTTP {e.code}: {err_body}") from e

        logger.info("WhatsApp (Evolution/Baileys) enviado para %s. key.id=%s",
                    numero, body.get('key', {}).get('id', ''))
        return True, body.get('key', {}).get('id', '')

    @staticmethod
    def _enviar_evolution_cloud_api(destinatario, mensagem, config):
        """
        Evolution API v2 — modo Cloud API (Meta oficial).

        Usa os campos phone_number_id e meta_access_token no payload;
        endpoint idêntico ao Baileys mas Evolution roteia para Meta Cloud API.
        """
        import urllib.request
        import urllib.error
        import json as _json

        if not all([config.api_url, config.api_key, config.instancia,
                    config.phone_number_id, config.meta_access_token]):
            raise ValueError(
                "Evolution Cloud API: api_url, api_key, instancia, "
                "phone_number_id e meta_access_token são obrigatórios"
            )

        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
        url = f"{config.api_url.rstrip('/')}/message/sendText/{config.instancia}"
        payload = {
            "number": numero,
            "text": mensagem,
            "delay": 1200,
            # Campos adicionais para Cloud API
            "phoneNumberId": config.phone_number_id,
            "accessToken": config.meta_access_token,
        }
        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "apikey": config.api_key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = _json.loads(resp.read())
        except urllib.error.HTTPError as e:
            err_body = e.read().decode('utf-8', errors='replace')
            raise ValueError(f"Evolution Cloud API HTTP {e.code}: {err_body}") from e

        logger.info("WhatsApp (Evolution/CloudAPI) enviado para %s. key.id=%s",
                    numero, body.get('key', {}).get('id', ''))
        return True, body.get('key', {}).get('id', '')

    @staticmethod
    def _enviar_zapi(destinatario, mensagem, config):
        """
        Z-API — POST /instances/{instancia}/token/{api_key}/send-text
        Header: Client-Token: <config.client_token>
        Body: {"phone": "<numero>", "message": "<mensagem>"}
        """
        import urllib.request
        import json as _json
        if not all([config.api_url, config.api_key, config.instancia]):
            raise ValueError("Z-API: api_url, api_key e instancia são obrigatórios")

        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')

        base = config.api_url.rstrip('/')
        url = f"{base}/instances/{config.instancia}/token/{config.api_key}/send-text"
        payload = {"phone": numero, "message": mensagem}
        headers = {"Content-Type": "application/json"}
        if config.client_token:
            headers["Client-Token"] = config.client_token

        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = _json.loads(resp.read())
        logger.info("WhatsApp (Z-API) enviado para %s. Response: %s", numero, body)
        ext_id = ''
        try:
            ext_id = body.get('zaapId', '') or body.get('messageId', '')
        except Exception:
            pass
        return True, ext_id

    @staticmethod
    def _enviar_bsp(destinatario, mensagem, config):
        """
        BSP Brasileiro (Hablla, Poli Digital, Digisac) — API compatível com Meta Cloud API.

        Hablla:      POST {api_url}/v1/{phone_number_id}/messages
        Poli Digital: POST {api_url}/v1/{phone_number_id}/messages
        Auth: Authorization: Bearer {api_key}
        Body: {"messaging_product":"whatsapp","to":"5511...","type":"text","text":{"body":"..."}}
        """
        import urllib.request
        import json as _json

        if not all([config.api_url, config.api_key, config.phone_number_id]):
            raise ValueError("BSP: api_url, api_key e phone_number_id são obrigatórios")

        numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
        base = config.api_url.rstrip('/')
        url = f"{base}/v1/{config.phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": numero,
            "type": "text",
            "text": {"body": mensagem},
        }
        req = urllib.request.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = _json.loads(resp.read())
        logger.info("WhatsApp (BSP) enviado para %s. Response: %s", numero, body)
        ext_id = ''
        try:
            ext_id = body.get('messages', [{}])[0].get('id', '')
        except Exception:
            pass
        return True, ext_id

    @staticmethod
    def verificar_numero(destinatario, config):
        """
        Verifica se um número está registrado no WhatsApp via Evolution API.
        POST /chat/whatsappNumbers/{instancia}
        Retorna True se existe, False caso contrário. Erros retornam None.
        Apenas suportado para provedor EVOLUTION.
        """
        if config.provedor != 'EVOLUTION':
            return None
        if not all([config.api_url, config.api_key, config.instancia]):
            return None
        try:
            import urllib.request
            import json as _json
            numero = ServicoWhatsApp._normalizar_numero(destinatario).lstrip('+')
            url = f"{config.api_url.rstrip('/')}/chat/whatsappNumbers/{config.instancia}"
            payload = {"numbers": [numero]}
            req = urllib.request.Request(
                url,
                data=_json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "apikey": config.api_key},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read())
            if isinstance(data, list) and data:
                return bool(data[0].get('exists', False))
            return False
        except Exception as e:
            logger.warning("Erro ao verificar numero WhatsApp %s: %s", destinatario, e)
            return None


def enviar_notificacao(tipo, destinatario, assunto, mensagem):
    """
    Função unificada para envio de notificações.

    Args:
        tipo (str): Tipo de notificação (EMAIL, SMS, WHATSAPP)
        destinatario (str): Destinatário da notificação
        assunto (str): Assunto (usado apenas para e-mail)
        mensagem (str): Mensagem a ser enviada

    Returns:
        tuple[bool, str]: (sucesso, external_id).
            external_id é o Twilio MessageSid (SMS/WhatsApp) ou Message-ID do e-mail.
            Retorna (False, '') em caso de exceção.

    Raises:
        EnvioBloqueadoModoTeste: modo de teste ativo sem destinatário de teste.
    """
    try:
        if tipo == TipoNotificacao.EMAIL:
            return ServicoEmail.enviar(destinatario, assunto, mensagem)
        elif tipo == TipoNotificacao.SMS:
            return ServicoSMS.enviar(destinatario, mensagem)
        elif tipo == TipoNotificacao.WHATSAPP:
            return ServicoWhatsApp.enviar(destinatario, mensagem)
        else:
            raise ValueError(f"Tipo de notificação inválido: {tipo}")

    except EnvioBloqueadoModoTeste:
        # Bloqueio do modo de teste não é falha de envio: o chamador registra
        # a notificação como BLOQUEADA (Notificacao.registrar_falha).
        raise
    except Exception as e:
        logger.exception("Erro ao enviar notificação %s para %s: %s", tipo, destinatario, e)
        return False, ''
