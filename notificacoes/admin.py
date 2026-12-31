"""
Configuração do Django Admin para o app Notificações

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.contrib import admin
from django.utils.html import format_html
from .models import (
    ConfiguracaoEmail, ConfiguracaoWhatsApp,
    Notificacao, TemplateNotificacao, RegraNotificacao, StatusNotificacao,
    SessaoConversaWhatsApp, ComprovantePendente, ASSUNTO_COMPROVANTE_RECEBIDO,
)
from .models import AtendimentoWhatsApp, EventoAtendimentoWhatsApp
from .tasks import reenviar_notificacao


class MantemSegredosMixin:
    """Segredos cifrados (core.fields.SegredoCifradoField) nunca voltam à tela:
    na edição, campo em branco mantém o valor salvo."""

    def _campos_segredo(self):
        from core.fields import SegredoCifradoField
        return [f.name for f in self.model._meta.fields if isinstance(f, SegredoCifradoField)]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj is not None:
            for nome in self._campos_segredo():
                campo = form.base_fields.get(nome)
                if campo is not None:
                    campo.required = False
                    campo.help_text = ((campo.help_text + ' ') if campo.help_text else '') + (
                        'Já cadastrado: deixe em branco para manter.' if getattr(obj, nome, '')
                        else '')
        return form

    def save_model(self, request, obj, form, change):
        if change and obj.pk:
            salvo = type(obj).objects.get(pk=obj.pk)
            for nome in self._campos_segredo():
                if nome in form.cleaned_data and not form.cleaned_data.get(nome):
                    setattr(obj, nome, getattr(salvo, nome))
        super().save_model(request, obj, form, change)


@admin.register(ConfiguracaoEmail)
class ConfiguracaoEmailAdmin(MantemSegredosMixin, admin.ModelAdmin):
    list_display = ['nome', 'host', 'porta', 'email_remetente', 'ativo']
    list_filter = ['ativo', 'usar_tls', 'usar_ssl']
    search_fields = ['nome', 'host', 'email_remetente']
    readonly_fields = ['criado_em', 'atualizado_em']

    def has_add_permission(self, request):
        # Cadastro único: com um registro, só se edita.
        return super().has_add_permission(request) and not self.model.objects.exists()


@admin.register(ConfiguracaoWhatsApp)
class ConfiguracaoWhatsAppAdmin(MantemSegredosMixin, admin.ModelAdmin):
    list_display = ['nome', 'provedor', 'numero_remetente', 'instancia', 'ativo']
    list_filter = ['provedor', 'ativo']
    search_fields = ['nome', 'numero_remetente', 'instancia']
    list_editable = ['ativo']
    readonly_fields = ['criado_em', 'atualizado_em']

    def has_add_permission(self, request):
        # Cadastro único: com um registro, só se edita.
        return super().has_add_permission(request) and not self.model.objects.exists()

    fieldsets = (
        ('Identificação', {
            'fields': ('nome', 'provedor', 'ativo'),
        }),
        ('Twilio', {
            'fields': ('account_sid', 'auth_token', 'numero_remetente'),
            'description': 'Preencha apenas para provedor <strong>TWILIO</strong>.',
            'classes': ('collapse',),
        }),
        ('API Config — Evolution / Z-API / BSP', {
            'fields': ('api_url', 'api_key', 'instancia', 'client_token',
                       'modo_evolution', 'phone_number_id', 'meta_access_token'),
            'description': (
                '<strong>Evolution API v2 (Baileys):</strong> api_url = http://servidor:8080, api_key = apikey, instancia = nome da instância. '
                'Modo Cloud API: modo_evolution = CLOUD_API, phone_number_id = número no Meta, meta_access_token = token permanent.<br>'
                '<strong>Z-API:</strong> api_url = https://api.z-api.io, api_key = token, instancia = instance ID, client_token = Client-Token header.<br>'
                '<strong>BSP Brasileiro (Hablla / Poli Digital / Digisac):</strong> api_url = https://app.hablla.com, api_key = Bearer token, phone_number_id = ID do número no Meta. '
                'Webhook: <code>/notificacoes/webhook/bsp/</code> — hub.verify_token = api_key.'
            ),
            'classes': ('collapse',),
        }),
        ('Metadados', {
            'fields': ('criado_em', 'atualizado_em'),
            'classes': ('collapse',),
        }),
    )


@admin.register(Notificacao)
class NotificacaoAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'tipo_badge',
        'destinatario',
        'parcela',
        'status_badge',
        'data_agendamento',
        'data_envio',
        'tentativas'
    ]
    list_select_related = ['parcela']
    list_filter = [
        'tipo',
        'status',
        'modo_teste',
        'origem',
        'data_agendamento',
        'data_envio'
    ]
    search_fields = [
        'destinatario',
        'assunto',
        'mensagem',
        'parcela__contrato__numero_contrato',
        'parcela__contrato__comprador__nome'
    ]
    # D18: organização responsável é histórico gravado na criação.
    readonly_fields = ['criado_em', 'atualizado_em', 'data_envio', 'tentativas',
                       'modo_teste', 'destino_efetivo',
                       'origem', 'imobiliaria', 'contabilidade']
    date_hierarchy = 'data_agendamento'

    fieldsets = (
        ('Informações da Notificação', {
            'fields': (
                'parcela',
                'origem',
                'imobiliaria',
                'contabilidade',
                'tipo',
                'destinatario',
                'modo_teste',
                'destino_efetivo',
            )
        }),
        ('Conteúdo', {
            'fields': (
                'assunto',
                'mensagem'
            )
        }),
        ('Status', {
            'fields': (
                'status',
                'data_agendamento',
                'data_envio',
                'tentativas',
                'erro_mensagem'
            )
        }),
        ('Metadados', {
            'fields': (
                'criado_em',
                'atualizado_em'
            ),
            'classes': ('collapse',)
        }),
    )

    def tipo_badge(self, obj):
        """Exibe um badge colorido para o tipo"""
        colors = {
            'EMAIL': '#007bff',
            'SMS': '#28a745',
            'WHATSAPP': '#25d366'
        }
        color = colors.get(obj.tipo, '#6c757d')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            obj.get_tipo_display()
        )
    tipo_badge.short_description = 'Tipo'

    def status_badge(self, obj):
        """Exibe um badge colorido para o status"""
        colors = {
            StatusNotificacao.PENDENTE: '#ffc107',
            StatusNotificacao.ENVIADA: '#28a745',
            StatusNotificacao.ERRO: '#dc3545',
            StatusNotificacao.CANCELADA: '#6c757d',
            StatusNotificacao.BLOQUEADA: '#B54708',
        }
        color = colors.get(obj.status, '#6c757d')
        text_color = 'black' if obj.status == StatusNotificacao.PENDENTE else 'white'
        return format_html(
            '<span style="background-color: {}; color: {}; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            text_color,
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'

    actions = ['reenviar_notificacoes', 'cancelar_notificacoes']

    def reenviar_notificacoes(self, request, queryset):
        """Reenvia as notificações selecionadas"""
        count = 0
        for notificacao in queryset:
            reenviar_notificacao.delay(notificacao.id)
            count += 1
        self.message_user(request, f'{count} notificação(ões) agendada(s) para reenvio.')
    reenviar_notificacoes.short_description = 'Reenviar Notificações'

    def cancelar_notificacoes(self, request, queryset):
        """Cancela as notificações selecionadas"""
        updated = queryset.update(status=StatusNotificacao.CANCELADA)
        self.message_user(request, f'{updated} notificação(ões) cancelada(s).')
    cancelar_notificacoes.short_description = 'Cancelar Notificações'


@admin.register(RegraNotificacao)
class RegraNotificacaoAdmin(admin.ModelAdmin):
    list_display = ['nome', 'tipo_gatilho', 'dias_offset', 'tipo_notificacao', 'template', 'ativo']
    list_select_related = ['template']
    list_filter = ['tipo_gatilho', 'tipo_notificacao', 'ativo']
    search_fields = ['nome']
    list_editable = ['ativo']
    readonly_fields = ['criado_em', 'atualizado_em']

    fieldsets = (
        ('Gatilho', {
            'fields': ('nome', 'tipo_gatilho', 'dias_offset', 'ativo'),
        }),
        ('Canal e Conteúdo', {
            'fields': ('tipo_notificacao', 'template'),
        }),
        ('Metadados', {
            'fields': ('criado_em', 'atualizado_em'),
            'classes': ('collapse',),
        }),
    )


@admin.register(TemplateNotificacao)
class TemplateNotificacaoAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nome', 'imobiliaria', 'canais_ativos', 'ativo', 'criado_em']
    list_select_related = ['imobiliaria']
    list_filter = ['codigo', 'ativo', 'imobiliaria']
    search_fields = ['nome', 'assunto', 'corpo', 'corpo_html']
    readonly_fields = ['criado_em', 'atualizado_em']
    autocomplete_fields = ['imobiliaria']

    fieldsets = (
        ('Identificação', {
            'fields': ('codigo', 'nome', 'imobiliaria', 'ativo'),
            'description': (
                'Deixe <strong>Imobiliária</strong> em branco para template global '
                '(usado por todas as imobiliárias).'
            ),
        }),
        ('E-mail', {
            'fields': ('assunto', 'corpo_html'),
        }),
        ('SMS / Texto simples', {
            'fields': ('corpo',),
            'classes': ('collapse',),
        }),
        ('WhatsApp', {
            'fields': ('corpo_whatsapp', 'corpo_whatsapp_interativo'),
            'classes': ('collapse',),
            'description': (
                'corpo_whatsapp_interativo (W-06): JSON com botões — '
                '{"title": "...", "body": "...", "footer": "...", '
                '"buttons": [{"id": "btn1", "title": "Texto"}]} (máx. 3). '
                'Suportado apenas em Evolution API modo Baileys.'
            ),
        }),
        ('Canal legado', {
            'fields': ('tipo',),
            'classes': ('collapse',),
            'description': 'Campo legado — canal detectado automaticamente pelos campos preenchidos.',
        }),
        ('Metadados', {
            'fields': ('criado_em', 'atualizado_em'),
            'classes': ('collapse',),
        }),
    )

    @admin.display(description='Canais')
    def canais_ativos(self, obj):
        canais = []
        if obj.tem_email:
            canais.append('E-mail')
        if obj.tem_sms:
            canais.append('SMS')
        if obj.tem_whatsapp:
            canais.append('WhatsApp')
        return ', '.join(canais) if canais else '—'


@admin.register(SessaoConversaWhatsApp)
class SessaoConversaWhatsAppAdmin(admin.ModelAdmin):
    list_display = ['numero_whatsapp', 'comprador', 'estado', 'ativo', 'atualizado_em']
    list_filter = ['estado', 'ativo']
    search_fields = ['numero_whatsapp', 'comprador__nome', 'comprador__cpf']
    readonly_fields = ['criado_em', 'atualizado_em']
    autocomplete_fields = ['comprador']
    list_select_related = ['comprador']
    ordering = ['-atualizado_em']
    actions = ['encerrar_sessoes']

    @admin.action(description='Encerrar sessões selecionadas')
    def encerrar_sessoes(self, request, queryset):
        count = 0
        for sessao in queryset.filter(ativo=True):
            sessao.encerrar()
            count += 1
        self.message_user(request, f'{count} sessão(ões) encerrada(s).')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('comprador')


class EventoAtendimentoWhatsAppInline(admin.TabularInline):
    model = EventoAtendimentoWhatsApp
    extra = 0
    can_delete = False
    fields = ['criado_em', 'tipo', 'de_situacao', 'para_situacao', 'usuario',
              'responsavel_anterior', 'responsavel', 'justificativa', 'observacao']
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(AtendimentoWhatsApp)
class AtendimentoWhatsAppAdmin(admin.ModelAdmin):
    """D35: só consulta — as mudanças de situação passam pela tela de atendimentos."""
    list_display = ['numero_whatsapp', 'comprador', 'imobiliaria', 'situacao',
                    'responsavel', 'solicitado_em', 'encerrado_em']
    list_filter = ['situacao', 'ultima_interacao', 'motivo_encerramento',
                   'justificativa_encerramento', 'imobiliaria']
    search_fields = ['numero_whatsapp', 'comprador__nome']
    list_select_related = ['comprador', 'imobiliaria', 'responsavel']
    inlines = [EventoAtendimentoWhatsAppInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ComprovantePendente)
class ComprovantePendenteAdmin(admin.ModelAdmin):
    """C-11 — Fila de comprovantes recebidos via WhatsApp aguardando revisão."""

    list_display = ['id', 'comprador_nome', 'parcela', 'destinatario', 'criado_em', 'acoes']
    search_fields = ['destinatario', 'mensagem', 'parcela__contrato__numero_contrato']
    readonly_fields = ['destinatario', 'assunto', 'mensagem', 'criado_em', 'atualizado_em',
                       'parcela', 'tipo', 'status', 'erro_mensagem']
    ordering = ['-criado_em']
    date_hierarchy = 'criado_em'
    actions = ['marcar_confirmado', 'marcar_cancelado']

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(assunto__startswith=ASSUNTO_COMPROVANTE_RECEBIDO,
                    status=StatusNotificacao.PENDENTE)
            .select_related('parcela__contrato__comprador')
        )

    def has_add_permission(self, request):
        return False

    def comprador_nome(self, obj):
        if obj.parcela and obj.parcela.contrato and obj.parcela.contrato.comprador:
            return obj.parcela.contrato.comprador.nome
        return obj.destinatario
    comprador_nome.short_description = 'Comprador'

    def acoes(self, obj):
        return format_html(
            '<a class="button" href="{}">Ver parcela</a>',
            f'/admin/financeiro/parcela/{obj.parcela_id}/change/' if obj.parcela_id else '#',
        )
    acoes.short_description = 'Ações'
    acoes.allow_tags = True

    @admin.action(description='Marcar comprovante como confirmado (cancelar notificação)')
    def marcar_confirmado(self, request, queryset):
        updated = queryset.update(status=StatusNotificacao.CANCELADA)
        self.message_user(request, f'{updated} comprovante(s) confirmado(s) — notificações canceladas.')

    @admin.action(description='Marcar como cancelado')
    def marcar_cancelado(self, request, queryset):
        updated = queryset.update(status=StatusNotificacao.CANCELADA)
        self.message_user(request, f'{updated} notificação(ões) cancelada(s).')
