"""
Configuração do Django Admin para o app Core

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.utils.html import format_html
from .models import Contabilidade, Imobiliaria, Imovel, Comprador, CompradorImobiliaria, ParametroSistema, LoteamentoOverlay, AcessoNegado, LogAuditoria, PerfilUsuario, registrar_auditoria


@admin.register(PerfilUsuario)
class PerfilUsuarioAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'papel', 'deve_trocar_senha')
    list_filter = ('papel', 'deve_trocar_senha')
    search_fields = ('usuario__username', 'usuario__email', 'usuario__first_name')
    raw_id_fields = ('usuario',)

    def save_model(self, request, obj, form, change):
        # D30: troca de perfil (administrador/comum) também vai para a auditoria.
        antes = None
        if change and obj.pk:
            antes = PerfilUsuario.objects.filter(pk=obj.pk).values_list('papel', flat=True).first()
        super().save_model(request, obj, form, change)
        if antes != obj.papel:
            registrar_auditoria(
                request, 'ACESSO_ALTERADO', entidade='PerfilUsuario', entidade_pk=obj.pk,
                descricao=f'Perfil de {obj.usuario.get_username()} pelo painel administrativo',
                dados={'usuario_id': obj.usuario_id, 'imobiliaria_id': None,
                       'antes': {'papel': antes} if antes is not None else None,
                       'depois': {'papel': obj.papel}})


# ─── D30: alterações de permissão de conta pelo painel administrativo ────────
User = get_user_model()


def _permissoes_da_conta(user):
    """Estado auditável das permissões de uma conta (sem nenhum segredo)."""
    return {
        'is_active': user.is_active, 'is_staff': user.is_staff,
        'is_superuser': user.is_superuser,
        'grupos': sorted(user.groups.values_list('name', flat=True)),
        'permissoes': sorted(user.user_permissions.values_list('codename', flat=True)),
    }


class UsuarioAdminAuditado(UserAdmin):
    """UserAdmin padrão + histórico de auditoria (quem, quando, alvo, antes/depois)
    de toda alteração de permissão: ativo, staff, superusuário, grupos e permissões."""

    def save_model(self, request, obj, form, change):
        antes = None
        if change and obj.pk:
            atual = User.objects.filter(pk=obj.pk).first()
            antes = _permissoes_da_conta(atual) if atual else None
        request._d30_permissoes_antes = antes
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        antes = getattr(request, '_d30_permissoes_antes', None)
        depois = _permissoes_da_conta(obj)
        if antes == depois:
            return
        registrar_auditoria(
            request, 'ACESSO_ALTERADO' if change else 'USUARIO_CRIADO',
            entidade='User', entidade_pk=obj.pk,
            descricao=f'Permissões da conta {obj.get_username()} pelo painel administrativo',
            dados={'usuario_id': obj.pk, 'imobiliaria_id': None,
                   'antes': antes, 'depois': depois})


try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass
admin.site.register(User, UsuarioAdminAuditado)
from .parametros import invalidar_cache


@admin.register(Contabilidade)
class ContabilidadeAdmin(admin.ModelAdmin):
    list_display = ['nome', 'razao_social', 'cnpj', 'responsavel', 'ativo', 'criado_em']
    list_filter = ['ativo', 'criado_em']
    search_fields = ['nome', 'razao_social', 'cnpj', 'responsavel']
    readonly_fields = ['criado_em', 'atualizado_em']
    fieldsets = (
        ('Informações Básicas', {
            'fields': ('nome', 'razao_social', 'cnpj')
        }),
        ('Contato', {
            'fields': ('endereco', 'telefone', 'email', 'responsavel')
        }),
        ('Status', {
            'fields': ('ativo', 'criado_em', 'atualizado_em')
        }),
    )


@admin.register(Imobiliaria)
class ImobiliariaAdmin(admin.ModelAdmin):
    list_display = ['nome', 'tipo_pessoa', 'documento_display', 'contabilidade', 'responsavel_financeiro', 'ativo']
    list_select_related = ['contabilidade']
    list_filter = ['ativo', 'tipo_pessoa', 'contabilidade', 'criado_em']
    search_fields = ['nome', 'razao_social', 'cnpj', 'cpf', 'responsavel_financeiro']
    readonly_fields = ['criado_em', 'atualizado_em']
    autocomplete_fields = ['contabilidade']
    fieldsets = (
        ('Tipo de Pessoa', {
            'fields': ('contabilidade', 'tipo_pessoa'),
            'description': 'Selecione PJ para empresa/imobiliária ou PF para vendedor pessoa física.',
        }),
        ('Identificação', {
            'fields': ('nome', 'razao_social', 'cnpj', 'cpf'),
            'description': 'Para PJ: preencha CNPJ. Para PF: preencha apenas CPF.',
        }),
        ('Contato', {
            'fields': ('endereco', 'telefone', 'email', 'responsavel_financeiro')
        }),
        ('Dados Bancários', {
            'fields': ('banco', 'agencia', 'conta', 'pix', 'metodos_cobranca')
        }),
        ('Identidade Visual (Boleto)', {
            'fields': ('logo', 'cor_marca', 'rodape_contato', 'marca_dagua'),
            'classes': ('collapse',),
            'description': 'Logo, cor de marca, rodapé e marca d\'água usados nos boletos Prawn (brcobranca ≥12.10.0).',
        }),
        ('Status', {
            'fields': ('ativo', 'criado_em', 'atualizado_em')
        }),
    )

    def documento_display(self, obj):
        return obj.documento or '—'
    documento_display.short_description = 'CNPJ / CPF'


@admin.register(Imovel)
class ImovelAdmin(admin.ModelAdmin):
    list_display = ['identificacao', 'loteamento', 'quadra', 'lote', 'complemento_lote', 'tipo', 'imobiliaria', 'area', 'disponivel', 'ativo']
    list_select_related = ['imobiliaria']
    list_filter = ['tipo', 'disponivel', 'ativo', 'imobiliaria', 'criado_em']
    search_fields = ['identificacao', 'loteamento', 'quadra', 'lote', 'endereco', 'matricula']
    readonly_fields = ['criado_em', 'atualizado_em']
    autocomplete_fields = ['imobiliaria']
    fieldsets = (
        ('Informações Básicas', {
            'fields': ('imobiliaria', 'tipo', 'identificacao', 'loteamento', 'quadra', 'lote', 'complemento_lote')
        }),
        ('Localização', {
            'fields': ('endereco', 'area')
        }),
        ('Documentação', {
            'fields': ('matricula', 'inscricao_municipal')
        }),
        ('Observações', {
            'fields': ('observacoes',)
        }),
        ('Status', {
            'fields': ('disponivel', 'ativo', 'criado_em', 'atualizado_em')
        }),
    )


class CompradorImobiliariaInline(admin.TabularInline):
    """D17: vínculos cadastrais do comprador com imobiliárias (o administrador
    vincula aqui um comprador já existente a outra imobiliária)."""
    model = CompradorImobiliaria
    extra = 0
    fields = ['imobiliaria', 'origem', 'criado_em']
    readonly_fields = ['criado_em']


@admin.register(Comprador)
class CompradorAdmin(admin.ModelAdmin):
    inlines = [CompradorImobiliariaInline]
    list_display = ['nome', 'cpf', 'email', 'celular', 'estado_civil', 'ativo']
    list_filter = ['estado_civil', 'ativo', 'notificar_email', 'notificar_sms', 'notificar_whatsapp', 'criado_em']
    search_fields = ['nome', 'cpf', 'email', 'telefone', 'celular']
    readonly_fields = ['criado_em', 'atualizado_em']
    fieldsets = (
        ('Informações Pessoais', {
            'fields': ('nome', 'cpf', 'rg', 'data_nascimento', 'estado_civil', 'profissao')
        }),
        ('Contato', {
            'fields': ('endereco', 'telefone', 'celular', 'email')
        }),
        ('Preferências de Notificação', {
            'fields': ('notificar_email', 'notificar_sms', 'notificar_whatsapp')
        }),
        ('Dados do Cônjuge', {
            'fields': ('conjuge_nome', 'conjuge_cpf', 'conjuge_rg'),
            'classes': ('collapse',)
        }),
        ('Observações', {
            'fields': ('observacoes',)
        }),
        ('Status', {
            'fields': ('ativo', 'criado_em', 'atualizado_em')
        }),
    )


@admin.register(ParametroSistema)
class ParametroSistemaAdmin(admin.ModelAdmin):
    list_display = ['chave', 'valor_admin', 'tipo', 'grupo', 'modificado_manualmente', 'atualizado_em']
    list_filter = ['grupo', 'tipo', 'modificado_manualmente']
    search_fields = ['chave', 'descricao']
    ordering = ['grupo', 'chave']
    readonly_fields = ['atualizado_em', 'modificado_manualmente']
    list_per_page = 50

    def get_readonly_fields(self, request, obj=None):
        # Nome, grupo, domínio e descrição são do sistema (sync_params_from_env).
        # Segredo: o valor fica cifrado e só se troca pela tela de configurações.
        if obj:
            campos = ['chave', 'grupo', 'tipo', 'opcoes', 'descricao', 'atualizado_em', 'modificado_manualmente']
            if obj.tipo == ParametroSistema.TIPO_SECRET:
                campos.append('valor_admin')
            return campos
        return ['atualizado_em', 'modificado_manualmente']

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj and obj.tipo == ParametroSistema.TIPO_SECRET:
            return [(nome, {**opcoes, 'fields': tuple('valor_admin' if f == 'valor' else f
                                                       for f in opcoes['fields'])})
                    for nome, opcoes in fieldsets]
        return fieldsets

    fieldsets = (
        (None, {
            'fields': ('chave', 'grupo', 'tipo', 'opcoes', 'descricao')
        }),
        ('Valor', {
            'fields': ('valor',),
            'description': 'Senha / Token: fica cifrado e não é exibido; troque pela tela de configurações.',
        }),
        ('Auditoria', {
            'fields': ('atualizado_em', 'modificado_manualmente'),
            'classes': ('collapse',),
        }),
    )

    def valor_admin(self, obj):
        if obj.tipo == ParametroSistema.TIPO_SECRET and obj.valor:
            return format_html('<span style="color:#999">••••••••</span>')
        return obj.valor or format_html('<em style="color:#ccc">—</em>')
    valor_admin.short_description = 'Valor'

    def save_model(self, request, obj, form, change):
        obj.modificado_manualmente = True
        super().save_model(request, obj, form, change)
        invalidar_cache()

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        invalidar_cache()


@admin.register(LoteamentoOverlay)
class LoteamentoOverlayAdmin(admin.ModelAdmin):
    list_display = ['nome_loteamento', 'imobiliaria', 'imagem', 'opacidade', 'ativo', 'atualizado_em']
    list_filter = ['ativo', 'imobiliaria', 'nome_loteamento']
    search_fields = ['nome_loteamento', 'imobiliaria__nome']
    list_select_related = ['imobiliaria']
    autocomplete_fields = ['imobiliaria']
    list_editable = ['opacidade', 'ativo']
    readonly_fields = ['criado_em', 'atualizado_em', 'preview_imagem']
    fieldsets = (
        ('Identificação', {
            'fields': ('imobiliaria', 'nome_loteamento', 'imagem', 'preview_imagem', 'opacidade', 'ativo'),
        }),
        ('Limites Geográficos (SW = Sudoeste, NE = Nordeste)', {
            'description': 'Define o retângulo sobre o qual a imagem será projetada no mapa.',
            'fields': (('lat_sw', 'lng_sw'), ('lat_ne', 'lng_ne')),
        }),
        ('Auditoria', {
            'fields': ('criado_em', 'atualizado_em'),
            'classes': ('collapse',),
        }),
    )

    def preview_imagem(self, obj):
        if obj.imagem:
            return format_html('<img src="{}" style="max-height:120px;max-width:300px;border:1px solid #ddd;border-radius:4px;">', obj.imagem.url)
        return '—'
    preview_imagem.short_description = 'Preview'


@admin.register(AcessoNegado)
class AcessoNegadoAdmin(admin.ModelAdmin):
    list_display = ['ip', 'usuario', 'url_resumida', 'status_code', 'timestamp']
    list_select_related = ['usuario']
    list_filter = ['status_code', 'timestamp']
    search_fields = ['ip', 'url', 'usuario__username']
    readonly_fields = ['ip', 'usuario', 'url', 'status_code', 'timestamp']
    date_hierarchy = 'timestamp'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def url_resumida(self, obj):
        return obj.url[:80] + '…' if len(obj.url) > 80 else obj.url
    url_resumida.short_description = 'URL'


@admin.register(LogAuditoria)
class LogAuditoriaAdmin(admin.ModelAdmin):
    list_display = ['timestamp', 'acao', 'usuario', 'entidade', 'entidade_pk', 'ip_address']
    list_select_related = ['usuario']
    list_filter = ['acao']
    search_fields = ['usuario__username', 'descricao', 'entidade_pk']
    date_hierarchy = 'timestamp'
    readonly_fields = ['timestamp', 'acao', 'usuario', 'entidade', 'entidade_pk', 'descricao', 'ip_address']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
