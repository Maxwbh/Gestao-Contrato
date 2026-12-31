"""
Views do app Notificacoes

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views import View
from django.views.generic import ListView, CreateView, UpdateView, DeleteView
from django.urls import reverse_lazy
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, HttpResponseNotAllowed
from django.db.models import Q, Count
from django.core.paginator import Paginator
from django.views.decorators.csrf import csrf_exempt
from django.utils import timezone
from core.mixins import PaginacaoMixin
import logging

from .models import (
    Notificacao, TemplateNotificacao,
    ConfiguracaoEmail, ConfiguracaoWhatsApp,
    RegraNotificacao, TipoGatilho, TipoNotificacao, StatusNotificacao,
)
from core.parametros import get_param


class CadastroUnicoMixin:
    """E-mail e WhatsApp têm um cadastro só: a lista abre o registro
    (ou o formulário de cadastro, se ainda não existe) e "novo" abre o
    registro que já existe."""
    url_editar = None
    url_criar = None

    def _existente(self):
        return self.model.objects.order_by('pk').first()


class CadastroUnicoListaMixin(CadastroUnicoMixin):
    def get(self, request, *args, **kwargs):
        obj = self._existente()
        if obj:
            return redirect(self.url_editar, pk=obj.pk)
        return redirect(self.url_criar)


class CadastroUnicoCriarMixin(CadastroUnicoMixin):
    def dispatch(self, request, *args, **kwargs):
        obj = self._existente()
        if obj and request.user.is_authenticated:
            return redirect(self.url_editar, pk=obj.pk)
        return super().dispatch(request, *args, **kwargs)
from .forms import ConfiguracaoEmailForm, ConfiguracaoWhatsAppForm, TemplateNotificacaoForm


# =============================================================================
# Integrações (servidores de e-mail e WhatsApp) — configuração global, válida
# para todas as imobiliárias: só a administração global (superusuário, D30).
# =============================================================================
def _exige_permissao_total(user):
    from core.models import usuario_tem_permissao_total
    if not usuario_tem_permissao_total(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied


class PermissaoTotalMixin(LoginRequiredMixin):
    """Telas de integração: só superusuário (403 para os demais)."""
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            _exige_permissao_total(request.user)
        return super().dispatch(request, *args, **kwargs)


def permissao_total_required(view):
    from functools import wraps

    @login_required
    @wraps(view)
    def _view(request, *args, **kwargs):
        _exige_permissao_total(request.user)
        return view(request, *args, **kwargs)
    return _view

logger = logging.getLogger(__name__)


def _notificacoes_do_usuario(user):
    """
    HU-20 / D18: histórico de notificações pelo escopo da organização gravada
    na criação (``Notificacao.objects.visiveis_para``). O superusuário vê
    todas; os demais (inclusive staff — D30), as da sua imobiliária ou
    contabilidade. Sem organização (sistema ou sem vínculo), só o superusuário.
    """
    return Notificacao.objects.select_related('parcela').visiveis_para(user)


_PERMS_REGUA = {
    'criar': 'notificacoes.add_regranotificacao',
    'editar': 'notificacoes.change_regranotificacao',
    'excluir': 'notificacoes.delete_regranotificacao',
}


def _pode_editar_regua(user, acao='editar'):
    """
    HU-20: a régua de cobrança é global (vale para todas as imobiliárias), então
    só o superusuário — ou quem recebeu a permissão Django do modelo — altera
    (D30: staff sem a permissão não altera).
    """
    from core.models import usuario_tem_permissao_total
    return usuario_tem_permissao_total(user) or user.has_perm(_PERMS_REGUA[acao])


def _negar_edicao_regua(request, ajax=False):
    if ajax:
        return JsonResponse(
            {'sucesso': False, 'erro': 'Sem permissão para alterar a régua de cobrança.'},
            status=403)
    messages.error(request, 'Sem permissão para alterar a régua de cobrança.')
    return redirect('notificacoes:listar_regras')


@login_required
def listar_notificacoes(request):
    """Lista as notificacoes das imobiliárias do usuário"""
    notificacoes = _notificacoes_do_usuario(request.user)

    # Filtros
    status = request.GET.get('status')
    if status:
        notificacoes = notificacoes.filter(status=status)

    tipo = request.GET.get('tipo')
    if tipo:
        notificacoes = notificacoes.filter(tipo=tipo)

    notificacoes = notificacoes.order_by('-data_agendamento')

    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(notificacoes, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'notificacoes': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
    }
    return render(request, 'notificacoes/listar.html', context)


@permissao_total_required
def configuracoes(request):
    """Exibe as configuracoes de notificacoes"""
    context = {
        'config_email': ConfiguracaoEmail.objects.filter(ativo=True).first(),
        'config_whatsapp': ConfiguracaoWhatsApp.objects.filter(ativo=True).first(),
        'twilio_configurado': all(get_param(c) for c in (
            'TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_PHONE_NUMBER')),
        'twilio_numero': get_param('TWILIO_PHONE_NUMBER', ''),
    }
    return render(request, 'notificacoes/configuracoes.html', context)


# =============================================================================
# CRUD VIEWS - CONFIGURACAO EMAIL
# =============================================================================

class ConfiguracaoEmailListView(PermissaoTotalMixin, CadastroUnicoListaMixin, View):
    """Cadastro único: abre o registro de e-mail ou o formulário de cadastro."""
    model = ConfiguracaoEmail
    url_editar = 'notificacoes:editar_config_email'
    url_criar = 'notificacoes:criar_config_email'


class ConfiguracaoEmailCreateView(PermissaoTotalMixin, CadastroUnicoCriarMixin, CreateView):
    """Cadastra o e-mail; se já existe, abre o registro."""
    model = ConfiguracaoEmail
    url_editar = 'notificacoes:editar_config_email'
    form_class = ConfiguracaoEmailForm
    template_name = 'notificacoes/config_email_form.html'
    success_url = reverse_lazy('notificacoes:listar_config_email')

    def form_valid(self, form):
        messages.success(self.request, f'Configuracao "{form.instance.nome}" criada com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao criar configuracao. Verifique os dados.')
        return super().form_invalid(form)


class ConfiguracaoEmailUpdateView(PermissaoTotalMixin, UpdateView):
    """Atualiza uma configuracao de email existente"""
    model = ConfiguracaoEmail
    form_class = ConfiguracaoEmailForm
    template_name = 'notificacoes/config_email_form.html'
    success_url = reverse_lazy('notificacoes:listar_config_email')

    def form_valid(self, form):
        # Se a senha estiver vazia, manter a anterior
        if not form.cleaned_data.get('senha'):
            form.instance.senha = ConfiguracaoEmail.objects.get(pk=self.object.pk).senha
        messages.success(self.request, f'Configuracao "{form.instance.nome}" atualizada com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao atualizar configuracao. Verifique os dados.')
        return super().form_invalid(form)


class ConfiguracaoEmailDeleteView(PermissaoTotalMixin, DeleteView):
    """Exclui uma configuracao de email"""
    model = ConfiguracaoEmail
    success_url = reverse_lazy('notificacoes:listar_config_email')
    template_name = 'notificacoes/config_email_confirm_delete.html'

    def form_valid(self, form):
        nome = self.object.nome
        response = super().form_valid(form)
        messages.success(self.request, f'Configuracao "{nome}" excluida com sucesso!')
        return response


@permissao_total_required
def testar_conexao_email(request, pk):
    """Testa a conexao com o servidor de email"""
    config = get_object_or_404(ConfiguracaoEmail, pk=pk)

    try:
        import smtplib
        from email.mime.text import MIMEText

        # Conectar ao servidor
        if config.usar_ssl:
            server = smtplib.SMTP_SSL(config.host, config.porta, timeout=10)
        else:
            server = smtplib.SMTP(config.host, config.porta, timeout=10)

        if config.usar_tls:
            server.starttls()

        # Autenticar
        server.login(config.usuario, config.senha)

        # Enviar email de teste
        msg = MIMEText('Este e um email de teste do Sistema de Gestao de Contratos.')
        msg['Subject'] = 'Teste de Conexao - Sistema de Gestao de Contratos'
        msg['From'] = f'{config.nome_remetente} <{config.email_remetente}>'
        msg['To'] = config.email_remetente

        server.sendmail(config.email_remetente, [config.email_remetente], msg.as_string())
        server.quit()

        return JsonResponse({
            'status': 'success',
            'message': f'Conexao bem sucedida! Email de teste enviado para {config.email_remetente}'
        })

    except Exception as e:
        logger.exception("Erro ao testar conexao email pk=%s: %s", pk, e)
        return JsonResponse({
            'status': 'error',
            'message': f'Erro na conexao: {str(e)}'
        }, status=400)


# =============================================================================
# CRUD VIEWS - CONFIGURACAO WHATSAPP
# =============================================================================

class ConfiguracaoWhatsAppListView(PermissaoTotalMixin, CadastroUnicoListaMixin, View):
    """Cadastro único: abre o registro de WhatsApp ou o formulário de cadastro."""
    model = ConfiguracaoWhatsApp
    url_editar = 'notificacoes:editar_config_whatsapp'
    url_criar = 'notificacoes:criar_config_whatsapp'


class ConfiguracaoWhatsAppCreateView(PermissaoTotalMixin, CadastroUnicoCriarMixin, CreateView):
    """Cadastra o WhatsApp; se já existe, abre o registro."""
    model = ConfiguracaoWhatsApp
    url_editar = 'notificacoes:editar_config_whatsapp'
    form_class = ConfiguracaoWhatsAppForm
    template_name = 'notificacoes/config_whatsapp_form.html'
    success_url = reverse_lazy('notificacoes:listar_config_whatsapp')

    def form_valid(self, form):
        messages.success(self.request, f'Configuracao "{form.instance.nome}" criada com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao criar configuracao. Verifique os dados.')
        return super().form_invalid(form)


class ConfiguracaoWhatsAppUpdateView(PermissaoTotalMixin, UpdateView):
    model = ConfiguracaoWhatsApp
    form_class = ConfiguracaoWhatsAppForm
    template_name = 'notificacoes/config_whatsapp_form.html'
    success_url = reverse_lazy('notificacoes:listar_config_whatsapp')

    def form_valid(self, form):
        # Chaves em branco já foram mantidas no clean() do formulário.
        messages.success(self.request, f'Configuracao "{form.instance.nome}" atualizada com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao atualizar configuracao. Verifique os dados.')
        return super().form_invalid(form)


class ConfiguracaoWhatsAppDeleteView(PermissaoTotalMixin, DeleteView):
    model = ConfiguracaoWhatsApp
    success_url = reverse_lazy('notificacoes:listar_config_whatsapp')
    template_name = 'notificacoes/config_whatsapp_confirm_delete.html'

    def form_valid(self, form):
        nome = self.object.nome
        response = super().form_valid(form)
        messages.success(self.request, f'Configuracao "{nome}" excluida com sucesso!')
        return response


@permissao_total_required
def testar_conexao_whatsapp(request, pk):
    """Testa a conexao com o provedor WhatsApp configurado."""
    config = get_object_or_404(ConfiguracaoWhatsApp, pk=pk)

    try:
        provedor = config.provedor

        if provedor == 'EVOLUTION':
            import urllib.request as _req
            import json as _json
            modo = getattr(config, 'modo_evolution', 'BAILEYS') or 'BAILEYS'

            # W-05: Cloud API mode — verifica token Meta via Graph API
            if modo == 'CLOUD_API':
                phone_number_id = getattr(config, 'phone_number_id', '') or ''
                meta_token = getattr(config, 'meta_access_token', '') or ''
                if not phone_number_id or not meta_token:
                    return JsonResponse({
                        'status': 'error',
                        'message': 'Modo Cloud API requer phone_number_id e meta_access_token configurados.',
                    }, status=400)
                graph_url = (
                    f"https://graph.facebook.com/v18.0/{phone_number_id}"
                    f"?fields=display_phone_number,verified_name,quality_rating"
                    f"&access_token={meta_token}"
                )
                req_meta = _req.Request(graph_url)
                try:
                    with _req.urlopen(req_meta, timeout=10) as resp_meta:
                        meta_data = _json.loads(resp_meta.read())
                    display = meta_data.get('display_phone_number', phone_number_id)
                    verified = meta_data.get('verified_name', '')
                    quality = meta_data.get('quality_rating', '')
                    return JsonResponse({
                        'status': 'success',
                        'message': (
                            f'Cloud API OK — número: {display}, nome: {verified}, '
                            f'qualidade: {quality}'
                        ),
                    })
                except Exception as meta_err:
                    return JsonResponse({
                        'status': 'error',
                        'message': f'Meta Graph API erro: {meta_err}',
                    }, status=400)

            # Baileys mode — verifica estado da instância Evolution
            url = f"{config.api_url.rstrip('/')}/instance/connectionState/{config.instancia}"
            req = _req.Request(url, headers={'apikey': config.api_key})
            with _req.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read())
            state = data.get('instance', {}).get('state', '') or data.get('state', '')
            if state == 'open':
                return JsonResponse({'status': 'success',
                                     'message': f'Instancia "{config.instancia}" conectada (state: open)'})
            return JsonResponse({'status': 'error',
                                 'message': f'Instancia nao conectada (state: {state})'}, status=400)

        elif provedor == 'ZAPI':
            import urllib.request as _req
            import json as _json
            base = config.api_url.rstrip('/')
            url = f"{base}/instances/{config.instancia}/token/{config.api_key}/status"
            headers = {'Content-Type': 'application/json'}
            if config.client_token:
                headers['Client-Token'] = config.client_token
            req = _req.Request(url, headers=headers)
            with _req.urlopen(req, timeout=10) as resp:
                data = _json.loads(resp.read())
            connected = data.get('connected', False)
            if connected:
                return JsonResponse({'status': 'success', 'message': 'Z-API conectada com sucesso'})
            return JsonResponse({'status': 'error', 'message': f'Z-API nao conectada: {data}'}, status=400)

        elif provedor == 'TWILIO':
            from twilio.rest import Client as TwilioClient
            client = TwilioClient(config.account_sid, config.auth_token)
            account = client.api.accounts(config.account_sid).fetch()
            return JsonResponse({'status': 'success', 'message': f'Twilio OK — conta: {account.friendly_name}'})

        else:
            return JsonResponse(
                {'status': 'error', 'message': f'Teste nao disponivel para provedor {provedor}'}, status=400
            )

    except Exception as e:
        logger.exception("Erro ao testar conexao whatsapp pk=%s: %s", pk, e)
        return JsonResponse({'status': 'error', 'message': f'Erro: {str(e)}'}, status=400)


@permissao_total_required
def configurar_webhook_evolution(request, pk):
    """
    Registra o webhook de delivery tracking na instância Evolution API.
    Chama POST {api_url}/webhook/set/{instancia} com a URL do sistema.
    """
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Metodo nao permitido'}, status=405)

    config = get_object_or_404(ConfiguracaoWhatsApp, pk=pk)
    if config.provedor != 'EVOLUTION':
        return JsonResponse({'status': 'error', 'message': 'Apenas Evolution API suportado'}, status=400)

    try:
        import urllib.request as _req
        import json as _json
        from django.conf import settings as _s

        site_url = getattr(_s, 'SITE_URL', request.build_absolute_uri('/').rstrip('/'))
        webhook_url = f"{site_url}/notificacoes/webhook/evolution/"

        payload = {
            'url': webhook_url,
            'enabled': True,
            'webhookByEvents': False,
            'webhookBase64': False,
            # MESSAGES_UPDATE: status delivery/read
            # MESSAGES_UPSERT: captura fromMe ao enviar (status inicial PENDING→sent)
            'events': ['MESSAGES_UPDATE', 'MESSAGES_UPSERT'],
        }
        url = f"{config.api_url.rstrip('/')}/webhook/set/{config.instancia}"
        req = _req.Request(
            url,
            data=_json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json', 'apikey': config.api_key},
            method='POST',
        )
        with _req.urlopen(req, timeout=10) as resp:
            data = _json.loads(resp.read())

        logger.info('[Evolution Webhook] Configurado para instancia=%s url=%s resp=%s',
                    config.instancia, webhook_url, data)
        return JsonResponse({
            'status': 'success',
            'message': f'Webhook configurado com sucesso → {webhook_url}',
            'webhook_url': webhook_url,
        })

    except Exception as e:
        logger.exception("Erro ao configurar webhook evolution pk=%s: %s", pk, e)
        return JsonResponse({'status': 'error', 'message': f'Erro: {str(e)}'}, status=400)


# =============================================================================
# WEBHOOK EVOLUTION API — Confirmação de entrega WhatsApp
# =============================================================================

# Mapeamento de status Evolution/Baileys/Cloud API → StatusEntrega
_EVOLUTION_STATUS_MAP = {
    # String values (Evolution API v2 — Baileys mode, uppercase)
    'PENDING': 'queued',
    'SERVER_ACK': 'sent',
    'DELIVERY_ACK': 'delivered',
    'READ': 'read',
    'PLAYED': 'read',
    'ERROR': 'failed',
    # W-04: Cloud API mode (Meta official) — lowercase strings
    'sent': 'sent',
    'delivered': 'delivered',
    'read': 'read',
    'failed': 'failed',
    'error': 'failed',
    'queued': 'queued',
    'warning': 'sent',     # Meta "warning" = message sent with quality issues
    # Numeric values (Baileys proto.WebMessageInfo.Status)
    0: 'queued',     # ERROR/PENDING
    1: 'queued',     # PENDING
    2: 'sent',       # SERVER_ACK
    3: 'delivered',  # DELIVERY_ACK
    4: 'read',       # READ
    5: 'read',       # PLAYED
    '0': 'queued',
    '1': 'queued',
    '2': 'sent',
    '3': 'delivered',
    '4': 'read',
    '5': 'read',
}

# W-08: Mapeamento Twilio → status canônico (mesmo conjunto do Evolution)
_TWILIO_STATUS_MAP = {
    'accepted': 'queued',
    'queued': 'queued',
    'sending': 'sent',
    'sent': 'sent',
    'delivered': 'delivered',
    'undelivered': 'failed',
    'failed': 'failed',
    'read': 'read',
}


def _config_evolution_pela_apikey(apikey, instancia=None):
    """Configuração Evolution ativa cuja api_key confere com a recebida. A chave
    fica cifrada no banco, então a conferência é em memória (tempo constante)."""
    import hmac as _hmac
    if not apikey:
        return None
    qs = ConfiguracaoWhatsApp.objects.filter(provedor='EVOLUTION', ativo=True)
    if instancia is not None:
        qs = qs.filter(instancia=instancia)
    for config in qs:
        if config.api_key and _hmac.compare_digest(config.api_key.encode(), str(apikey).encode()):
            return config
    return None


@csrf_exempt
def webhook_evolution(request):
    """
    Recebe callbacks de status de entrega da Evolution API (MESSAGES_UPDATE / MESSAGES_UPSERT).

    Suporta dois formatos de payload (W-04):

    1. Evolution API v2 nativo (Baileys e Cloud API):
       {"event": "messages.update", "instance": "nome", "data": [...]}

    2. Meta Cloud API nativo (relay direto da Evolution no modo Cloud API):
       {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {...}}]}]}

    Valida apikey recebida no header ou no payload contra ConfiguracaoWhatsApp.
    Atualiza Notificacao.status_entrega e Notificacao.data_confirmacao.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    try:
        import json as _json
        body = _json.loads(request.body)
    except Exception:
        return HttpResponse('Bad Request', status=400)

    # W-04: Detectar formato Meta Cloud API nativo
    # (Evolution em modo Cloud API pode encaminhar o payload bruto do Meta)
    if body.get('object') == 'whatsapp_business_account':
        # HU-19: o formato Meta também exige a apikey da instância — sem isso
        # qualquer POST anônimo alterava status de entrega e acionava o chatbot.
        apikey_meta = request.META.get('HTTP_APIKEY', '') or body.get('apikey', '')
        if not apikey_meta or not _config_evolution_pela_apikey(apikey_meta):
            logger.warning(
                '[Webhook Evolution] payload Meta sem apikey válida rejeitado — ip=%s',
                request.META.get('REMOTE_ADDR')
            )
            return HttpResponse('Forbidden', status=403)
        return _webhook_evolution_meta_format(request, body)

    event = body.get('event', '')
    instance_name = body.get('instance', '')

    # Validar apikey: header ou campo no payload (obrigatório — Opção A de segurança)
    apikey_header = request.META.get('HTTP_APIKEY', '')
    apikey_payload = body.get('apikey', '')
    apikey = apikey_header or apikey_payload

    if not apikey:
        logger.warning(
            '[Webhook Evolution] Requisição sem apikey rejeitada — instance=%s ip=%s',
            instance_name, request.META.get('REMOTE_ADDR')
        )
        return HttpResponse('Forbidden', status=403)

    config = _config_evolution_pela_apikey(apikey, instancia=instance_name)
    if not config:
        logger.warning(
            '[Webhook Evolution] apikey invalida — instance=%s ip=%s',
            instance_name, request.META.get('REMOTE_ADDR')
        )
        return HttpResponse('Forbidden', status=403)

    is_update = event in ('messages.update', 'MESSAGES_UPDATE')
    is_upsert = event in ('messages.upsert', 'MESSAGES_UPSERT')

    if not (is_update or is_upsert):
        return HttpResponse('OK', status=200)

    data_list = body.get('data', [])
    if not isinstance(data_list, list):
        data_list = [data_list]

    updated_total = 0
    for item in data_list:
        key = item.get('key', {})
        message_id = key.get('id', '').strip()
        from_me = key.get('fromMe', False)

        if not message_id:
            continue

        # Mensagem recebida do cliente → chatbot (fromMe=False, evento upsert)
        if not from_me and is_upsert:
            _processar_mensagem_inbound(item, config, request)
            continue

        if not from_me:
            continue

        if is_update:
            # MESSAGES_UPDATE: status mudou (SERVER_ACK, DELIVERY_ACK, READ, PLAYED)
            update = item.get('update', {})
            raw_status = update.get('status', '')
            status_entrega = _EVOLUTION_STATUS_MAP.get(raw_status)
            if not status_entrega:
                continue
        else:
            # MESSAGES_UPSERT: mensagem recém-enviada — captura status inicial
            raw_status = item.get('status', item.get('messageStatus', ''))
            status_entrega = _EVOLUTION_STATUS_MAP.get(raw_status, 'queued')

        updated = Notificacao.objects.filter(external_id=message_id).update(
            status_entrega=status_entrega,
            data_confirmacao=timezone.now(),
        )
        updated_total += updated

    logger.info(
        '[Webhook Evolution] event=%s instance=%s itens=%d atualizados=%d',
        event, instance_name, len(data_list), updated_total
    )
    return HttpResponse('OK', status=200)


def _processar_mensagem_inbound(item, config, request):
    """Extrai texto/mídia de um item MESSAGES_UPSERT e despacha para o chatbot."""
    from notificacoes.whatsapp_bot import WhatsAppBotService

    remote_jid = item.get('key', {}).get('remoteJid', '')
    telefone = remote_jid.replace('@s.whatsapp.net', '').replace('@g.us', '')

    # Ignorar grupos
    if '@g.us' in remote_jid:
        return

    msg_content = item.get('message', {})
    texto = (
        msg_content.get('conversation')
        or msg_content.get('extendedTextMessage', {}).get('text', '')
        or ''
    ).strip()

    tipo_msg = 'text'
    if 'imageMessage' in msg_content or 'documentMessage' in msg_content:
        tipo_msg = 'media'

    try:
        WhatsAppBotService().processar(
            telefone=telefone,
            mensagem=texto,
            tipo_msg=tipo_msg,
            config_wa=config,
        )
    except Exception:
        logger.exception('[Webhook Evolution] erro no chatbot para %s', telefone)


def _webhook_evolution_meta_format(request, body):
    """
    W-04: Processa payload no formato nativo Meta Cloud API.

    Estrutura:
    {
      "object": "whatsapp_business_account",
      "entry": [{
        "id": "<WABA_ID>",
        "changes": [{
          "value": {
            "messaging_product": "whatsapp",
            "statuses": [{"id": "<wamid>", "status": "delivered", "recipient_id": "55..."}],
            "messages": [{"from": "55...", "id": "<wamid>", "type": "text", "text": {...}}]
          },
          "field": "messages"
        }]
      }]
    }
    """
    phone_number_id_header = request.META.get('HTTP_X_PHONE_NUMBER_ID', '')
    config = None
    if phone_number_id_header:
        config = ConfiguracaoWhatsApp.objects.filter(
            provedor='EVOLUTION',
            phone_number_id=phone_number_id_header,
            ativo=True,
        ).first()

    updated_total = 0
    for entry in body.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value', {})

            # Status updates (delivery tracking)
            for st in value.get('statuses', []):
                wamid = st.get('id', '').strip()
                raw_status = st.get('status', '')
                status_entrega = _EVOLUTION_STATUS_MAP.get(raw_status)
                if wamid and status_entrega:
                    updated = Notificacao.objects.filter(external_id=wamid).update(
                        status_entrega=status_entrega,
                        data_confirmacao=timezone.now(),
                    )
                    updated_total += updated

            # Inbound messages (chatbot)
            if config:
                for msg in value.get('messages', []):
                    telefone = msg.get('from', '').strip()
                    if not telefone:
                        continue
                    msg_type = msg.get('type', 'text')
                    texto = ''
                    if msg_type == 'text':
                        texto = msg.get('text', {}).get('body', '').strip()
                    tipo_msg = 'text' if msg_type == 'text' else 'media'
                    try:
                        from notificacoes.whatsapp_bot import WhatsAppBotService
                        WhatsAppBotService().processar(
                            telefone=telefone,
                            mensagem=texto,
                            tipo_msg=tipo_msg,
                            config_wa=config,
                        )
                    except Exception:
                        logger.exception('[Webhook Meta] erro no chatbot para %s', telefone)

    logger.info('[Webhook Meta Cloud API] updated=%d', updated_total)
    return HttpResponse('OK', status=200)


# =============================================================================
# CRUD VIEWS - TEMPLATE NOTIFICACAO (Mensagens de Email)
# =============================================================================
# Escopo (revisão de acesso A3): o template de uma imobiliária é visto por
# quem tem acesso a ela, editado com pode_editar e excluído com pode_excluir
# nela. O template global (sem imobiliária) vale para todas: todos o veem,
# mas só a administração global (superusuário — D30) o altera ou exclui.

def _templates_visiveis(user):
    from core.models import usuario_tem_permissao_total, get_imobiliarias_usuario
    qs = TemplateNotificacao.objects.all()
    if usuario_tem_permissao_total(user):
        return qs
    return qs.filter(Q(imobiliaria__isnull=True) | Q(imobiliaria__in=get_imobiliarias_usuario(user)))


def imobiliarias_editaveis(user):
    from core.models import get_imobiliarias_editaveis
    return get_imobiliarias_editaveis(user)


def _pode_criar_template(user):
    """Superusuário (pode criar global) ou quem edita em alguma imobiliária."""
    from core.models import usuario_tem_permissao_total
    return usuario_tem_permissao_total(user) or imobiliarias_editaveis(user).exists()


def _pode_editar_template(user, template):
    from core.models import usuario_tem_permissao_total, usuario_pode_editar
    if template.imobiliaria_id is None:
        return usuario_tem_permissao_total(user)
    return usuario_pode_editar(user, template.imobiliaria)


def _pode_excluir_template(user, template):
    from core.models import usuario_tem_permissao_total, usuario_pode_excluir
    if template.imobiliaria_id is None:
        return usuario_tem_permissao_total(user)
    return usuario_pode_excluir(user, template.imobiliaria)


def _negar_template(request, motivo):
    from django.core.exceptions import PermissionDenied
    logger.warning('Acesso negado ao template: %s (usuário %s, %s %s)', motivo,
                   request.user.pk, request.method, request.path)
    raise PermissionDenied


class TemplateNotificacaoListView(LoginRequiredMixin, PaginacaoMixin, ListView):
    """Lista os templates de notificacao visíveis ao usuário"""
    model = TemplateNotificacao
    template_name = 'notificacoes/template_list.html'
    context_object_name = 'templates'
    paginate_by = 20

    def get_queryset(self):
        queryset = _templates_visiveis(self.request.user).select_related('imobiliaria').order_by('codigo', 'nome')

        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(nome__icontains=search) |
                Q(assunto__icontains=search) |
                Q(corpo__icontains=search)
            )

        codigo = self.request.GET.get('codigo')
        if codigo:
            queryset = queryset.filter(codigo=codigo)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['total_templates'] = _templates_visiveis(user).count()
        context['search'] = self.request.GET.get('search', '')
        context['codigo_selecionado'] = self.request.GET.get('codigo', '')
        context['pode_criar_template'] = _pode_criar_template(user)
        for template in context.get('templates') or []:
            template.pode_editar = _pode_editar_template(user, template)
            template.pode_excluir = _pode_excluir_template(user, template)

        # Para filtros
        from .models import TipoTemplate
        context['tipos_template'] = TipoTemplate.choices
        return context


class TemplateNotificacaoCreateView(LoginRequiredMixin, CreateView):
    """Cria um novo template de notificacao"""
    model = TemplateNotificacao
    form_class = TemplateNotificacaoForm
    template_name = 'notificacoes/template_form.html'
    success_url = reverse_lazy('notificacoes:listar_templates')

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not _pode_criar_template(request.user):
            _negar_template(request, 'criar sem imobiliária editável')
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, f'Template "{form.instance.nome}" criado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao criar template. Verifique os dados.')
        return super().form_invalid(form)


class TemplateNotificacaoUpdateView(LoginRequiredMixin, UpdateView):
    """Atualiza um template de notificacao existente"""
    model = TemplateNotificacao
    form_class = TemplateNotificacaoForm
    template_name = 'notificacoes/template_form.html'
    success_url = reverse_lazy('notificacoes:listar_templates')

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not _pode_editar_template(self.request.user, obj):
            _negar_template(self.request, f'editar {obj.pk}')
        return obj

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def form_valid(self, form):
        messages.success(self.request, f'Template "{form.instance.nome}" atualizado com sucesso!')
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(self.request, 'Erro ao atualizar template. Verifique os dados.')
        return super().form_invalid(form)


class TemplateNotificacaoDeleteView(LoginRequiredMixin, DeleteView):
    """Exclui um template de notificacao"""
    model = TemplateNotificacao
    success_url = reverse_lazy('notificacoes:listar_templates')
    template_name = 'notificacoes/template_confirm_delete.html'

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        if not _pode_excluir_template(self.request.user, obj):
            _negar_template(self.request, f'excluir {obj.pk}')
        return obj

    def form_valid(self, form):
        nome = self.object.nome
        response = super().form_valid(form)
        messages.success(self.request, f'Template "{nome}" excluido com sucesso!')
        return response


@login_required
def duplicar_template(request, pk):
    """Duplica um template existente (POST).

    A cópia nasce inativa. Para o superusuário ela é global, como antes. Os
    demais recebem a cópia numa imobiliária em que podem editar e que ainda
    não tenha template desse tipo (um por tipo em cada imobiliária).
    """
    from core.models import usuario_tem_permissao_total
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    template_original = get_object_or_404(_templates_visiveis(request.user), pk=pk)

    if usuario_tem_permissao_total(request.user):
        destino = None
    else:
        editaveis = imobiliarias_editaveis(request.user)
        if not editaveis.exists():
            _negar_template(request, f'duplicar {pk} sem imobiliária editável')
        ocupadas = TemplateNotificacao.objects.filter(
            codigo=template_original.codigo, imobiliaria__isnull=False).values('imobiliaria_id')
        destino = editaveis.exclude(pk__in=ocupadas).order_by('nome').first()
        if destino is None:
            messages.error(request, (
                'Suas imobiliárias já têm um template deste tipo. Edite o existente em vez de duplicar.'))
            return redirect('notificacoes:listar_templates')

    # Criar copia
    template_novo = TemplateNotificacao.objects.create(
        nome=f'{template_original.nome} (Copia)',
        codigo=template_original.codigo,
        imobiliaria=destino,
        assunto=template_original.assunto,
        corpo=template_original.corpo,
        corpo_html=template_original.corpo_html,
        corpo_whatsapp=template_original.corpo_whatsapp,
        ativo=False  # Inativo por padrao
    )

    messages.success(request, f'Template duplicado como "{template_novo.nome}"')
    return redirect('notificacoes:editar_template', pk=template_novo.pk)


@login_required
def preview_template(request, pk):
    """Visualiza preview do template com dados de exemplo"""
    template = get_object_or_404(_templates_visiveis(request.user), pk=pk)

    from django.utils import timezone
    from notificacoes.models import TipoTemplate
    hoje_str = timezone.localdate().strftime('%d/%m/%Y')

    # Dados de exemplo — base (boleto/parcela)
    contexto_exemplo = {
        'NOMECOMPRADOR': 'Joao da Silva',
        'CPFCOMPRADOR': '123.456.789-00',
        'CNPJCOMPRADOR': '12.345.678/0001-00',
        'EMAILCOMPRADOR': 'joao@exemplo.com',
        'TELEFONECOMPRADOR': '(11) 3333-4444',
        'CELULARCOMPRADOR': '(11) 99999-8888',
        'ENDERECOCOMPRADOR': 'Rua das Flores, 123 - Centro - Sao Paulo/SP',
        'NOMEIMOBILIARIA': 'Imobiliaria Exemplo',
        'CNPJIMOBILIARIA': '98.765.432/0001-00',
        'TELEFONEIMOBILIARIA': '(11) 2222-3333',
        'EMAILIMOBILIARIA': 'contato@imobiliaria.com',
        'NUMEROCONTRATO': 'CTR-2024-0001',
        'DATACONTRATO': '01/01/2024',
        'VALORTOTAL': 'R$ 150.000,00',
        'TOTALPARCELAS': '120',
        'IMOVEL': 'Lote 15, Quadra 3',
        'LOTEAMENTO': 'Residencial Primavera',
        'ENDERECOIMOVEL': 'Rua das Acaias, Lote 15 - Zona Rural',
        'PARCELA': '5/120',
        'NUMEROPARCELA': '5',
        'VALORPARCELA': 'R$ 1.250,00',
        'DATAVENCIMENTO': '15/06/2024',
        'DIASATRASO': '10',
        'VALORJUROS': 'R$ 12,50',
        'VALORMULTA': 'R$ 25,00',
        'VALORTOTALPARCELA': 'R$ 1.287,50',
        'NOSSONUMERO': '12345678901',
        'LINHADIGITAVEL': '23793.38128 60000.000003 12345.678901 1 92350000125000',
        'CODIGOBARRAS': '23791923500001250003381286000000001234567890',
        'STATUSBOLETO': 'Registrado',
        'VALORBOLETO': 'R$ 1.287,50',
        'DATAATUAL': hoje_str,
        'HORAATUAL': '14:30',
        'LINKBOLETO': 'https://sistema.com/boleto/12345',
    }

    # Dados adicionais para relatórios
    if template.codigo == TipoTemplate.RELATORIO_SEMANAL:
        contexto_exemplo.update({
            'PERIODORELATORIO': '14/04/2025 a 20/04/2025',
            'QTDRECEBIMENTOS': '18',
            'VALORRECEBIMENTOS': 'R$ 22.500,00',
            'QTDINADIMPLENTES': '5',
            'VALORINADIMPLENTES': 'R$ 6.250,00',
            'QTDAVENCER': '12',
            'VALORAVENCER': 'R$ 15.000,00',
        })
    elif template.codigo == TipoTemplate.RELATORIO_MENSAL:
        tabela_exemplo = (
            '<table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;width:100%;">'
            '<thead><tr style="background:#f0f0f0;">'
            '<th>Imobiliária</th><th>Contratos Ativos</th>'
            '<th>Recebimentos</th><th>Valor Recebido</th>'
            '<th>Inadimplentes</th><th>Valor Inadimplente</th>'
            '<th>Reajustes</th></tr></thead><tbody>'
            '<tr><td>Imobiliária Exemplo</td><td>45</td><td>32</td>'
            '<td>R$ 40.000,00</td><td>3</td><td>R$ 3.750,00</td><td>5</td></tr>'
            '</tbody></table>'
        )
        contexto_exemplo.update({
            'NOMECONTABILIDADE': 'Contabilidade Exemplo Ltda',
            'MESREFERENCIA': 'março/2025',
            'PERIODORELATORIO': '01/03/2025 a 31/03/2025',
            'QTDCONTRATOSATIVOS': '45',
            'QTDRECEBIMENTOS': '32',
            'VALORRECEBIMENTOS': 'R$ 40.000,00',
            'QTDINADIMPLENTES': '3',
            'VALORINADIMPLENTES': 'R$ 3.750,00',
            'QTDREAJUSTES': '5',
            'TABELAIMOBILIARIAS': tabela_exemplo,
        })

    assunto, corpo, corpo_html, corpo_whatsapp = template.renderizar(contexto_exemplo)

    return JsonResponse({
        'nome': template.nome,
        'tem_email': template.tem_email,
        'tem_sms': template.tem_sms,
        'tem_whatsapp': template.tem_whatsapp,
        'assunto': assunto,
        'corpo': corpo,
        'corpo_html': corpo_html,
        'corpo_whatsapp': corpo_whatsapp,
    })


# ==========================================================================
# 3.27 — Configurações de Notificação: Régua (RegraNotificacao) CRUD
# ==========================================================================

def _nome_imobiliaria_exemplo(user):
    """Nome usado na prévia: a primeira imobiliária do usuário, se houver."""
    from core.models import get_imobiliarias_usuario
    imob = get_imobiliarias_usuario(user).order_by('nome').first()
    return imob.nome if imob else ''


def _agenda_regua(user):
    """HU-20: itens da régua com situação de hoje e próximo envio (sem enviar)."""
    from datetime import date
    from . import regua
    hoje = date.today()
    agenda = []
    for item in regua.itens_regua():
        agenda.append({
            'item': item,
            'hoje': regua.estimar(item, user, hoje=hoje) if item.ativo else None,
            'proximo': regua.proximo_envio(item, user, hoje=hoje),
            'historico': regua.historico_hoje(item, user, hoje=hoje),
        })
    return agenda


@login_required
def listar_regras_notificacao(request):
    """Lista e gerencia as regras de notificação (régua de cobrança)."""
    from . import regua
    regras = RegraNotificacao.objects.select_related('template').order_by('tipo_gatilho', 'dias_offset')
    # A régua é global: quem a edita escolhe entre todos os templates; os
    # demais só veem os nomes dos templates a que têm acesso.
    templates = (TemplateNotificacao.objects.all() if _pode_editar_regua(request.user, 'editar')
                 else _templates_visiveis(request.user)).order_by('nome')

    context = {
        'agenda': _agenda_regua(request.user),
        'horizonte_proximo_envio': regua.HORIZONTE_PROXIMO_ENVIO,
        'pode_testar_regra': _pode_editar_regua(request.user, 'editar'),
        'regras': regras,
        'templates': templates,
        'tipos_gatilho': TipoGatilho.choices,
        'tipos_notificacao': TipoNotificacao.choices,
        'pode_criar_regra': _pode_editar_regua(request.user, 'criar'),
        'pode_editar_regra': _pode_editar_regua(request.user, 'editar'),
        'pode_excluir_regra': _pode_editar_regua(request.user, 'excluir'),
    }
    return render(request, 'notificacoes/regras_notificacao.html', context)


@login_required
def criar_regra_notificacao(request):
    """Cria uma nova regra de notificação."""
    if request.method != 'POST':
        return redirect('notificacoes:listar_regras')
    if not _pode_editar_regua(request.user, 'criar'):
        return _negar_edicao_regua(request)

    nome = request.POST.get('nome', '').strip()
    tipo_gatilho = request.POST.get('tipo_gatilho', '')
    dias_offset = request.POST.get('dias_offset', '0')
    tipo_notificacao = request.POST.get('tipo_notificacao', TipoNotificacao.EMAIL)
    template_id = request.POST.get('template') or None
    ativo = request.POST.get('ativo') == 'on'

    try:
        dias_offset = int(dias_offset)
    except (ValueError, TypeError):
        dias_offset = 0

    try:
        template = TemplateNotificacao.objects.get(pk=template_id) if template_id else None
        regra = RegraNotificacao.objects.create(
            nome=nome,
            tipo_gatilho=tipo_gatilho,
            dias_offset=dias_offset,
            tipo_notificacao=tipo_notificacao,
            template=template,
            ativo=ativo,
        )
        messages.success(request, f'Regra "{regra.nome}" criada com sucesso.')
    except Exception as e:
        messages.error(request, f'Erro ao criar regra: {e}')

    return redirect('notificacoes:listar_regras')


@login_required
def editar_regra_notificacao(request, pk):
    """Edita uma regra de notificação existente."""
    regra = get_object_or_404(RegraNotificacao, pk=pk)

    if request.method != 'POST':
        return redirect('notificacoes:listar_regras')
    if not _pode_editar_regua(request.user, 'editar'):
        return _negar_edicao_regua(request)

    regra.nome = request.POST.get('nome', regra.nome).strip()
    regra.tipo_gatilho = request.POST.get('tipo_gatilho', regra.tipo_gatilho)
    try:
        regra.dias_offset = int(request.POST.get('dias_offset', regra.dias_offset))
    except (ValueError, TypeError):
        pass
    regra.tipo_notificacao = request.POST.get('tipo_notificacao', regra.tipo_notificacao)
    template_id = request.POST.get('template') or None
    regra.template = TemplateNotificacao.objects.filter(pk=template_id).first() if template_id else None
    regra.ativo = request.POST.get('ativo') == 'on'

    try:
        regra.save()
        messages.success(request, f'Regra "{regra.nome}" atualizada.')
    except Exception as e:
        messages.error(request, f'Erro ao atualizar: {e}')

    return redirect('notificacoes:listar_regras')


@login_required
def excluir_regra_notificacao(request, pk):
    """Exclui uma regra de notificação."""
    regra = get_object_or_404(RegraNotificacao, pk=pk)
    if request.method == 'POST':
        if not _pode_editar_regua(request.user, 'excluir'):
            return _negar_edicao_regua(request)
        nome = regra.nome
        regra.delete()
        messages.success(request, f'Regra "{nome}" excluída.')
    return redirect('notificacoes:listar_regras')


@login_required
def previa_regra_notificacao(request):
    """HU-20: assunto e texto de um item da régua com dados de exemplo (JSON)."""
    from . import regua
    item = regua.item_por_chave(request.GET.get('item', ''))
    if item is None:
        return JsonResponse({'sucesso': False, 'erro': 'Item da régua não encontrado.'}, status=404)
    conteudo = regua.previa(item, _nome_imobiliaria_exemplo(request.user))
    return JsonResponse({
        'sucesso': True,
        'canal': item.canal_nome,
        'quando': item.quando,
        'assunto': conteudo['assunto'],
        'mensagem': conteudo['mensagem'],
    })


@login_required
def testar_regra_notificacao(request):
    """
    HU-20: envia a prévia de um item da régua para o próprio operador.

    Passa pelos serviços de envio normais, então o modo de teste do .env (D01)
    redireciona ou bloqueia. Não grava notificação nem altera a régua.
    """
    from . import regua
    if request.method != 'POST':
        return JsonResponse({'sucesso': False}, status=405)
    if not _pode_editar_regua(request.user, 'editar'):
        return JsonResponse(
            {'sucesso': False, 'erro': 'Sem permissão para testar a régua de cobrança.'},
            status=403)
    item = regua.item_por_chave(request.POST.get('item', ''))
    if item is None:
        return JsonResponse({'sucesso': False, 'erro': 'Item da régua não encontrado.'}, status=404)
    try:
        envio = regua.enviar_teste(item, request.user, _nome_imobiliaria_exemplo(request.user))
    except regua.TesteIndisponivel as e:
        return JsonResponse({'sucesso': False, 'erro': str(e)}, status=400)
    except Exception:
        logger.exception('[Régua] falha no envio de teste do item %s', item.chave)
        return JsonResponse({
            'sucesso': False,
            'erro': f'O {item.canal_nome} não foi enviado: o provedor recusou ou não respondeu. '
                    'Confira a configuração do canal e tente de novo.',
        }, status=502)
    aviso = (' O modo de teste está ativo: a mensagem foi para o destinatário de teste.'
             if envio['modo_teste'] else '')
    return JsonResponse({
        'sucesso': True,
        'mensagem': f'Teste enviado por {item.canal_nome} para {envio["destino"]}.{aviso}',
    })


@login_required
def toggle_regra_notificacao(request, pk):
    """Ativa/desativa uma regra via AJAX (POST)."""
    regra = get_object_or_404(RegraNotificacao, pk=pk)
    if request.method == 'POST':
        if not _pode_editar_regua(request.user, 'editar'):
            return _negar_edicao_regua(request, ajax=True)
        regra.ativo = not regra.ativo
        regra.save(update_fields=['ativo'])
        return JsonResponse({'sucesso': True, 'ativo': regra.ativo})
    return JsonResponse({'sucesso': False}, status=405)


# =============================================================================
# PAINEL DE CONTROLE DE MENSAGENS
# =============================================================================

# W-08: Labels unificados — conjunto canônico válido para Evolution e Twilio
_STATUS_ENTREGA_LABELS = {
    'queued': 'Enfileirado',
    'sent': 'Enviado',
    'delivered': 'Entregue',
    'read': 'Lido',
    'failed': 'Falhou',
    # E-mail — rastreamento local
    'clicked': 'Clicado (link)',
    'bounced': 'Bounce (NDR)',
    'opened': 'Aberto (pixel)',
}

_STATUS_ENTREGA_CHOICES = [
    # Conjunto canônico (Evolution + Twilio normalizado)
    ('queued', 'Enfileirado'),
    ('sent', 'Enviado'),
    ('delivered', 'Entregue'),
    ('read', 'Lido'),
    ('failed', 'Falhou'),
    # E-mail — rastreamento local
    ('clicked', 'Clicado (link)'),
    ('bounced', 'Bounce (NDR)'),
    ('opened', 'Aberto (pixel)'),
]


@login_required
def painel_mensagens(request):
    """
    Painel de controle de mensagens: histórico completo com status de envio
    e confirmação de entrega (SMS/WhatsApp via Twilio webhook; e-mail via Message-ID).
    """
    qs = _notificacoes_do_usuario(request.user)

    # --- Filtros ---
    f_tipo = request.GET.get('tipo', '').strip()
    f_status = request.GET.get('status', '').strip()
    f_status_entrega = request.GET.get('status_entrega', '').strip()
    f_data_inicio = request.GET.get('data_inicio', '').strip()
    f_data_fim = request.GET.get('data_fim', '').strip()
    f_busca = request.GET.get('busca', '').strip()

    if f_tipo:
        qs = qs.filter(tipo=f_tipo)
    if f_status:
        qs = qs.filter(status=f_status)
    if f_status_entrega:
        qs = qs.filter(status_entrega=f_status_entrega)
    if f_data_inicio:
        try:
            qs = qs.filter(data_agendamento__date__gte=f_data_inicio)
        except Exception:
            pass
    if f_data_fim:
        try:
            qs = qs.filter(data_agendamento__date__lte=f_data_fim)
        except Exception:
            pass
    if f_busca:
        qs = qs.filter(
            Q(destinatario__icontains=f_busca) |
            Q(assunto__icontains=f_busca) |
            Q(external_id__icontains=f_busca)
        )

    qs = qs.order_by('-data_agendamento')

    # --- Agregações (sobre o queryset filtrado) — 1 GROUP BY em vez de 4 queries ---
    stats_status: dict = {}
    stats_tipo: dict = {}
    stats_entrega: dict = {}
    total_sem_confirmacao = 0
    for row in qs.values('status', 'tipo', 'status_entrega').annotate(c=Count('id')):
        stats_status[row['status']] = stats_status.get(row['status'], 0) + row['c']
        stats_tipo[row['tipo']] = stats_tipo.get(row['tipo'], 0) + row['c']
        if row['status_entrega']:
            stats_entrega[row['status_entrega']] = stats_entrega.get(row['status_entrega'], 0) + row['c']
        if row['status'] == StatusNotificacao.ENVIADA and not row['status_entrega']:
            total_sem_confirmacao += row['c']

    total = sum(stats_status.values())
    total_entregues = stats_entrega.get('delivered', 0) + stats_entrega.get('read', 0)
    total_falhos = stats_entrega.get('failed', 0) + stats_entrega.get('undelivered', 0)

    # --- Paginação ---
    per_page = request.GET.get('per_page', '25')
    try:
        per_page = min(int(per_page), 100)
    except (ValueError, TypeError):
        per_page = 25

    paginator = Paginator(qs, per_page)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        'notificacoes': page_obj,
        'page_obj': page_obj,
        'paginator': paginator,
        'is_paginated': paginator.num_pages > 1,
        'total': total,
        'total_entregues': total_entregues,
        'total_falhos': total_falhos,
        'total_sem_confirmacao': total_sem_confirmacao,
        'stats_status': stats_status,
        'stats_tipo': stats_tipo,
        'stats_entrega': stats_entrega,
        'status_entrega_labels': _STATUS_ENTREGA_LABELS,
        # Filtros para manter na forma
        'f_tipo': f_tipo,
        'f_status': f_status,
        'f_status_entrega': f_status_entrega,
        'f_data_inicio': f_data_inicio,
        'f_data_fim': f_data_fim,
        'f_busca': f_busca,
        'tipos_notificacao': TipoNotificacao.choices,
        'status_notificacao_choices': StatusNotificacao.choices,
        'status_entrega_choices': _STATUS_ENTREGA_CHOICES,
    }
    from notificacoes.atendimento_whatsapp import imobiliarias_que_atende
    context['pode_atender_whatsapp'] = imobiliarias_que_atende(request.user).exists()
    return render(request, 'notificacoes/painel_mensagens.html', context)


@login_required
def reenviar_notificacao_ajax(request, pk):
    """
    Reenvia uma notificação com erro diretamente (síncrono).
    Render Free Tier não suporta Celery workers — execução inline.
    """
    if request.method != 'POST':
        return JsonResponse({'sucesso': False, 'erro': 'Método não permitido'}, status=405)

    # D18: só reenvia quem vê a notificação; fora do escopo, 404.
    notificacao = get_object_or_404(_notificacoes_do_usuario(request.user), pk=pk)

    notificacao.status = StatusNotificacao.PENDENTE
    notificacao.erro_mensagem = ''
    notificacao.external_id = ''
    notificacao.status_entrega = ''
    notificacao.data_confirmacao = None
    notificacao.save(update_fields=[
        'status', 'erro_mensagem', 'external_id', 'status_entrega', 'data_confirmacao'
    ])

    from .tasks import reenviar_notificacao as _task
    try:
        _task(pk)  # Síncrono — sem Celery no Render Free Tier
        logger.info("[Painel] Reenvio síncrono concluído para notificacao pk=%s", pk)
    except Exception as exc:
        logger.exception("[Painel] Erro no reenvio síncrono pk=%s: %s", pk, exc)
        return JsonResponse({'sucesso': False, 'erro': str(exc)}, status=500)

    notificacao.refresh_from_db(fields=['status', 'erro_mensagem'])
    return JsonResponse({
        'sucesso': True,
        'status': notificacao.status,
        'erro_mensagem': notificacao.erro_mensagem,
    })


# =============================================================================
# WEBHOOK TWILIO — Confirmação de entrega SMS / WhatsApp
# =============================================================================

def _get_twilio_auth_token():
    """Retorna o Twilio auth_token do banco ou das settings."""
    from core.parametros import get_param
    token = get_param('TWILIO_AUTH_TOKEN', '')
    if token:
        return token

    config_wa = ConfiguracaoWhatsApp.objects.filter(ativo=True, provedor='TWILIO').first()
    if config_wa and config_wa.auth_token:
        return config_wa.auth_token
    return ''


def track_click(request, token):
    """
    Registra o clique no link do boleto e redireciona para o download.

    URL: /notificacoes/track/<uuid>/click/
    Sem autenticação — acessado pelo destinatário do e-mail.

    O destino é reconstruído a partir da parcela vinculada à notificação,
    eliminando qualquer risco de open-redirect por parâmetro de URL.
    """
    from django.conf import settings as _s
    from django.shortcuts import redirect as _redirect

    message_id = f"<{token}@gestao-contrato>"

    # Atualizar status da notificação
    Notificacao.objects.filter(external_id=message_id).update(
        status_entrega='clicked',
        data_confirmacao=timezone.now(),
    )
    logger.info('[ClickTracking] token=%s message_id=%s', token, message_id)

    # Destino: URL de download do boleto (reconstruído a partir da parcela)
    # Procura a notificação para obter a parcela
    notificacao = Notificacao.objects.filter(external_id=message_id).select_related('parcela').first()
    if notificacao and notificacao.parcela_id:
        site_url = getattr(_s, 'SITE_URL', '').rstrip('/')
        destino = f"{site_url}/financeiro/parcelas/{notificacao.parcela_id}/boleto/download/"
    else:
        destino = getattr(_s, 'SITE_URL', '') or '/'

    return _redirect(destino)


@csrf_exempt
def webhook_twilio(request):
    """
    Recebe callbacks de status de entrega do Twilio (SMS e WhatsApp).

    Twilio posta para esta URL (configurada em TWILIO_STATUS_CALLBACK_URL ou
    diretamente no console Twilio) quando o status de uma mensagem muda.
    Campos recebidos: MessageSid, MessageStatus, To, From, AccountSid.

    Valida a assinatura X-Twilio-Signature antes de processar.
    Atualiza Notificacao.status_entrega e Notificacao.data_confirmacao.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    # Validar assinatura Twilio. Grupo D: sem auth_token não há como
    # conferir a origem — recusa em vez de aceitar sem validar.
    auth_token = _get_twilio_auth_token()
    if not auth_token:
        logger.warning(
            '[Webhook Twilio] Recusado: nenhum auth_token configurado para validar '
            'a assinatura — ip=%s', request.META.get('REMOTE_ADDR'))
        return HttpResponse('Forbidden', status=403)
    try:
        from twilio.request_validator import RequestValidator
        validator = RequestValidator(auth_token)
        url = request.build_absolute_uri()
        signature = request.META.get('HTTP_X_TWILIO_SIGNATURE', '')
        if not validator.validate(url, request.POST, signature):
            logger.warning(
                '[Webhook Twilio] Assinatura inválida — ip=%s url=%s',
                request.META.get('REMOTE_ADDR'), url
            )
            return HttpResponse('Forbidden', status=403)
    except ImportError:
        logger.error('[Webhook Twilio] Recusado: twilio.request_validator indisponível')
        return HttpResponse('Forbidden', status=403)
    except Exception as exc:
        logger.warning('[Webhook Twilio] Erro na validação de assinatura: %s', exc)
        return HttpResponse('Forbidden', status=403)

    message_sid = request.POST.get('MessageSid', '').strip()
    raw_status = request.POST.get('MessageStatus', '').strip()

    if not message_sid or not raw_status:
        return HttpResponse('Bad Request', status=400)

    # W-08: normalizar para o conjunto canônico (mesmo do Evolution)
    status_entrega = _TWILIO_STATUS_MAP.get(raw_status, raw_status)

    updated = Notificacao.objects.filter(external_id=message_sid).update(
        status_entrega=status_entrega,
        data_confirmacao=timezone.now(),
    )

    logger.info(
        '[Webhook Twilio] SID=%s raw_status=%s status_entrega=%s registros=%d',
        message_sid, raw_status, status_entrega, updated
    )
    return HttpResponse('OK', status=200)


@csrf_exempt
def webhook_bsp(request):
    """
    W-07: Recebe callbacks de BSPs brasileiros (Hablla, Poli Digital, Digisac).

    Os BSPs expõem webhooks no formato Meta Cloud API:
      GET  ?hub.mode=subscribe&hub.verify_token=<token>&hub.challenge=<n>  → challenge
      POST corpo JSON Meta Cloud API (statuses + messages)

    Autenticação: todo POST precisa de X-Hub-Signature-256 (HMAC-SHA256 do corpo)
    feita com a api_key de uma configuração BSP ativa. Sem o cabeçalho, sem chave
    configurada ou com assinatura que não confere, responde 403 e não altera nada.
    O chatbot só atende a configuração cuja chave assinou o pedido.
    """
    if request.method == 'GET':
        # Verificação de webhook (Meta hub protocol)
        mode = request.GET.get('hub.mode', '')
        challenge = request.GET.get('hub.challenge', '')
        verify_token = request.GET.get('hub.verify_token', '')
        config = ConfiguracaoWhatsApp.objects.filter(provedor='BSP', ativo=True).first()
        expected_token = config.api_key if config else ''
        # Grupo D: sem token configurado, "vazio == vazio" não confirma nada.
        if mode == 'subscribe' and expected_token and verify_token == expected_token:
            return HttpResponse(challenge, content_type='text/plain')
        return HttpResponse('Forbidden', status=403)

    if request.method != 'POST':
        return HttpResponseNotAllowed(['GET', 'POST'])

    # Assinatura obrigatória: antes ela só era conferida quando vinha, e um POST
    # anônimo sem o cabeçalho alterava status de entrega e acionava o chatbot.
    import hmac as _hmac
    import hashlib as _hashlib
    ip = request.META.get('REMOTE_ADDR')
    sig_header = request.META.get('HTTP_X_HUB_SIGNATURE_256', '')
    if not sig_header:
        logger.warning('[Webhook BSP] Recusado: POST sem X-Hub-Signature-256 — ip=%s', ip)
        return HttpResponse('Forbidden', status=403)
    configs_bsp = [
        c for c in ConfiguracaoWhatsApp.objects.filter(provedor='BSP', ativo=True) if c.api_key
    ]
    if not configs_bsp:
        logger.warning(
            '[Webhook BSP] Recusado: nenhuma configuração BSP ativa com chave para validar '
            'a assinatura — ip=%s', ip)
        return HttpResponse('Forbidden', status=403)
    assinantes = [
        c for c in configs_bsp
        if _hmac.compare_digest(
            sig_header,
            'sha256=' + _hmac.new(c.api_key.encode(), request.body, _hashlib.sha256).hexdigest(),
        )
    ]
    if not assinantes:
        logger.warning('[Webhook BSP] Assinatura inválida — ip=%s', ip)
        return HttpResponse('Forbidden', status=403)

    import json as _json
    try:
        body = _json.loads(request.body)
    except (ValueError, _json.JSONDecodeError):
        return HttpResponse('Bad Request', status=400)

    updated_total = 0
    # Reutiliza o mesmo parser do formato Meta Cloud API
    for entry in body.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value', {})

            for st in value.get('statuses', []):
                wamid = st.get('id', '').strip()
                raw_status = st.get('status', '')
                status_entrega = _EVOLUTION_STATUS_MAP.get(raw_status)
                if wamid and status_entrega:
                    updated = Notificacao.objects.filter(external_id=wamid).update(
                        status_entrega=status_entrega,
                        data_confirmacao=timezone.now(),
                    )
                    updated_total += updated

            # Inbound messages → chatbot, só na configuração que assinou o pedido
            phone_number_id_val = value.get('metadata', {}).get('phone_number_id', '')
            config_chatbot = None
            if phone_number_id_val:
                config_chatbot = next(
                    (c for c in assinantes if c.phone_number_id == phone_number_id_val), None
                )
            for msg in value.get('messages', []):
                telefone = msg.get('from', '').strip()
                if not telefone or not config_chatbot:
                    continue
                msg_type = msg.get('type', 'text')
                texto = ''
                if msg_type == 'text':
                    texto = msg.get('text', {}).get('body', '').strip()
                try:
                    from notificacoes.whatsapp_bot import WhatsAppBotService
                    WhatsAppBotService().processar(
                        telefone=telefone,
                        mensagem=texto,
                        tipo_msg='text' if msg_type == 'text' else 'media',
                        config_wa=config_chatbot,
                    )
                except Exception:
                    logger.exception('[Webhook BSP] erro no chatbot para %s', telefone)

    logger.info('[Webhook BSP] updated=%d', updated_total)
    return HttpResponse('OK', status=200)
