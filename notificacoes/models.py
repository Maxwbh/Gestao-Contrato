"""
Modelos do Sistema de Notificações

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
"""
from django.db import models
from django.utils import timezone
from core.models import TimeStampedModel


class TipoNotificacao(models.TextChoices):
    """Tipos de notificação disponíveis"""
    EMAIL = 'EMAIL', 'E-mail'
    SMS = 'SMS', 'SMS'
    WHATSAPP = 'WHATSAPP', 'WhatsApp'


class StatusNotificacao(models.TextChoices):
    """Status da notificação"""
    PENDENTE = 'PENDENTE', 'Pendente'
    ENVIADA = 'ENVIADA', 'Enviada'
    ERRO = 'ERRO', 'Erro'
    CANCELADA = 'CANCELADA', 'Cancelada'
    BLOQUEADA = 'BLOQUEADA', 'Bloqueada (modo de teste)'


# C-11: assunto do registro de comprovante enviado pelo comprador. É um aviso
# interno que fica na fila de revisão (ComprovantePendente) até ser confirmado
# ou cancelado; as filas de envio não o despacham.
ASSUNTO_COMPROVANTE_RECEBIDO = 'Comprovante recebido'

# Status de contrato (contratos.StatusContrato) que não recebem cobrança
# automática da régua: cancelado (D09), suspenso e quitado.
STATUS_CONTRATO_SEM_COBRANCA = ('CANCELADO', 'SUSPENSO', 'QUITADO')


class OrigemNotificacao(models.TextChoices):
    """D18 (HU-20): de onde a notificação partiu — define quem pode vê-la."""
    PARCELA = 'PARCELA', 'Parcela'
    CONTRATO = 'CONTRATO', 'Contrato'
    COMPRADOR = 'COMPRADOR', 'Comprador'
    IMOBILIARIA = 'IMOBILIARIA', 'Imobiliária'
    CONTABILIDADE = 'CONTABILIDADE', 'Contabilidade'
    SISTEMA = 'SISTEMA', 'Sistema'


class NotificacaoQuerySet(models.QuerySet):
    def visiveis_para(self, user):
        """
        D18 (HU-20): escopo de visualização pela organização gravada na criação.

        - superusuário: todas (staff segue o escopo dos seus acessos — D30);
        - com imobiliária: quem tem acesso a essa imobiliária;
        - só com contabilidade: quem tem acesso a essa contabilidade
          (AcessoUsuario ativo nela — ``get_contabilidades_usuario``);
        - sem organização (sistema ou sem vínculo identificável): ninguém além
          do administrador global.
        """
        from core.models import (
            get_contabilidades_usuario, get_imobiliarias_usuario,
            usuario_tem_permissao_total,
        )
        if not getattr(user, 'is_authenticated', False):
            return self.none()
        if usuario_tem_permissao_total(user):
            return self.all()
        return self.filter(
            models.Q(imobiliaria__in=get_imobiliarias_usuario(user))
            | models.Q(imobiliaria__isnull=True,
                       contabilidade__in=get_contabilidades_usuario(user))
        )


class StatusEntrega(models.TextChoices):
    """Status de entrega retornado pelo provedor ou detectado localmente."""
    # Twilio SMS/WhatsApp
    ACEITO = 'accepted', 'Aceito'
    ENFILEIRADO = 'queued', 'Enfileirado'
    ENVIANDO = 'sending', 'Enviando'
    ENVIADO = 'sent', 'Enviado'
    ENTREGUE = 'delivered', 'Entregue'
    NAO_ENTREGUE = 'undelivered', 'Não entregue'
    FALHOU = 'failed', 'Falhou'
    LIDO = 'read', 'Lido'
    # E-mail — rastreamento local
    CLICADO = 'clicked', 'Clicado (link)'
    BOUNCED = 'bounced', 'Bounce (NDR)'
    ABERTO = 'opened', 'Aberto (pixel)'


class ConfiguracaoEmail(TimeStampedModel):
    """Configurações de servidor de e-mail"""
    nome = models.CharField(max_length=100, verbose_name='Nome da Configuração')
    host = models.CharField(max_length=255, verbose_name='Servidor SMTP')
    porta = models.IntegerField(default=587, verbose_name='Porta')
    usuario = models.CharField(max_length=255, verbose_name='Usuário')
    senha = models.CharField(max_length=255, verbose_name='Senha')
    usar_tls = models.BooleanField(default=True, verbose_name='Usar TLS')
    usar_ssl = models.BooleanField(default=False, verbose_name='Usar SSL')
    email_remetente = models.EmailField(verbose_name='E-mail Remetente')
    nome_remetente = models.CharField(
        max_length=100,
        default='Sistema de Gestão de Contratos',
        verbose_name='Nome do Remetente'
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Configuração de E-mail'
        verbose_name_plural = 'Configurações de E-mail'

    def __str__(self):
        return self.nome


class ConfiguracaoSMS(TimeStampedModel):
    """Configurações de serviço de SMS"""
    nome = models.CharField(max_length=100, verbose_name='Nome da Configuração')
    provedor = models.CharField(
        max_length=50,
        choices=[
            ('TWILIO', 'Twilio'),
            ('NEXMO', 'Nexmo/Vonage'),
            ('AWS_SNS', 'AWS SNS'),
        ],
        default='TWILIO',
        verbose_name='Provedor'
    )
    account_sid = models.CharField(max_length=255, verbose_name='Account SID')
    auth_token = models.CharField(max_length=255, verbose_name='Auth Token')
    numero_remetente = models.CharField(
        max_length=20,
        verbose_name='Número Remetente',
        help_text='Número de telefone do remetente (formato internacional)'
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Configuração de SMS'
        verbose_name_plural = 'Configurações de SMS'

    def __str__(self):
        return self.nome


class ConfiguracaoWhatsApp(TimeStampedModel):
    """Configurações de serviço de WhatsApp"""
    nome = models.CharField(max_length=100, verbose_name='Nome da Configuração')
    provedor = models.CharField(
        max_length=50,
        choices=[
            ('TWILIO', 'Twilio'),
            ('META', 'Meta (WhatsApp Business API)'),
            ('EVOLUTION', 'Evolution API (self-hosted)'),
            ('ZAPI', 'Z-API'),
            ('BSP', 'BSP Brasileiro (Hablla / Poli Digital / Digisac)'),
        ],
        default='TWILIO',
        verbose_name='Provedor'
    )
    # Twilio / Meta fields
    account_sid = models.CharField(max_length=255, blank=True, verbose_name='Account SID')
    auth_token = models.CharField(max_length=255, blank=True, verbose_name='Auth Token')
    numero_remetente = models.CharField(
        max_length=30,
        blank=True,
        verbose_name='Número WhatsApp Remetente',
        help_text='Twilio/Meta: whatsapp:+5511999999999. Z-API: número sem prefixo.'
    )
    # Evolution API / Z-API fields
    api_url = models.URLField(
        blank=True,
        verbose_name='URL da API',
        help_text='Evolution: http://seu-servidor:8080. Z-API: https://api.z-api.io.'
    )
    api_key = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='API Key / Token',
        help_text='Evolution: apikey do cabeçalho. Z-API: token da instância.'
    )
    instancia = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Instância / Instance',
        help_text='Evolution: nome da instância. Z-API: ID da instância.'
    )
    # Z-API additional field
    client_token = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Client-Token (Z-API)',
        help_text='Cabeçalho Client-Token exigido pela Z-API.'
    )
    # Evolution Cloud API (W-01, W-02)
    modo_evolution = models.CharField(
        max_length=10,
        choices=[('BAILEYS', 'Baileys (self-hosted padrão)'), ('CLOUD_API', 'Cloud API (Meta oficial)')],
        default='BAILEYS',
        blank=True,
        verbose_name='Modo Evolution',
        help_text='BAILEYS: instância local via QR Code. CLOUD_API: usa Meta Cloud API oficial.',
    )
    phone_number_id = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='Phone Number ID (Cloud API)',
        help_text='Meta Cloud API: ID do número de telefone no Meta Business.',
    )
    meta_access_token = models.CharField(
        max_length=512,
        blank=True,
        verbose_name='Access Token Meta (Cloud API)',
        help_text='Meta Cloud API: token de acesso permanente do Meta Business.',
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Configuração de WhatsApp'
        verbose_name_plural = 'Configurações de WhatsApp'

    def __str__(self):
        return f"{self.nome} ({self.get_provedor_display()})"


class Notificacao(TimeStampedModel):
    """Modelo para gerenciar notificações enviadas"""

    parcela = models.ForeignKey(
        'financeiro.Parcela',
        on_delete=models.CASCADE,
        related_name='notificacoes',
        verbose_name='Parcela',
        null=True,
        blank=True
    )
    tipo = models.CharField(
        max_length=20,
        choices=TipoNotificacao.choices,
        verbose_name='Tipo'
    )

    # D18 (HU-20): organização responsável, gravada na criação e preservada
    # como histórico (não acompanha mudanças posteriores do contrato).
    # PROTECT: uma organização com histórico de comunicação não é apagada
    # (o projeto desativa com `ativo=False`); SET_NULL esconderia o registro
    # de quem o enviou e o deixaria visível só ao administrador global.
    origem = models.CharField(
        max_length=20,
        choices=OrigemNotificacao.choices,
        blank=True,
        default='',
        verbose_name='Origem',
        help_text='De onde partiu a notificação. Vazio: sem vínculo identificável'
    )
    imobiliaria = models.ForeignKey(
        'core.Imobiliaria',
        on_delete=models.PROTECT,
        related_name='notificacoes',
        verbose_name='Imobiliária responsável',
        null=True,
        blank=True
    )
    contabilidade = models.ForeignKey(
        'core.Contabilidade',
        on_delete=models.PROTECT,
        related_name='notificacoes',
        verbose_name='Contabilidade responsável',
        null=True,
        blank=True
    )

    destinatario = models.CharField(
        max_length=255,
        verbose_name='Destinatário',
        help_text='E-mail, telefone ou número WhatsApp do destinatário'
    )
    assunto = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Assunto',
        help_text='Assunto da mensagem (usado em e-mails)'
    )
    mensagem = models.TextField(verbose_name='Mensagem')

    # Status
    status = models.CharField(
        max_length=20,
        choices=StatusNotificacao.choices,
        default=StatusNotificacao.PENDENTE,
        verbose_name='Status'
    )
    data_agendamento = models.DateTimeField(
        default=timezone.now,
        verbose_name='Data de Agendamento'
    )
    data_envio = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Data de Envio'
    )
    tentativas = models.IntegerField(
        default=0,
        verbose_name='Tentativas de Envio'
    )
    erro_mensagem = models.TextField(
        blank=True,
        verbose_name='Mensagem de Erro'
    )

    # Auditoria do modo de teste (D01): `destinatario` guarda o destinatário
    # original; aqui fica para onde a mensagem foi de fato.
    modo_teste = models.BooleanField(
        default=False,
        verbose_name='Modo de teste',
        help_text='Envio feito (ou bloqueado) com o modo de teste ativo'
    )
    destino_efetivo = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Destino efetivo',
        help_text='Para onde a mensagem foi enviada. Em modo de teste, o destinatário de teste'
    )

    # Rastreamento de entrega
    external_id = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='ID Externo',
        help_text='Twilio MessageSid ou Message-ID do e-mail para rastreamento'
    )
    status_entrega = models.CharField(
        max_length=20,
        blank=True,
        choices=StatusEntrega.choices,
        verbose_name='Status de Entrega',
        help_text='Status confirmado pelo provedor: queued, sending, sent, delivered, undelivered, failed, read'
    )
    data_confirmacao = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Data de Confirmação',
        help_text='Quando o provedor confirmou a entrega ou falha via webhook'
    )

    class Meta:
        verbose_name = 'Notificação'
        verbose_name_plural = 'Notificações'
        ordering = ['-data_agendamento']
        indexes = [
            models.Index(fields=['status', 'data_agendamento']),
            models.Index(fields=['parcela']),
            models.Index(fields=['external_id'], name='notif_external_id_idx'),
            models.Index(fields=['parcela', 'status'], name='notif_parcela_status_idx'),
        ]

    objects = NotificacaoQuerySet.as_manager()

    def __str__(self):
        return f"{self.get_tipo_display()} - {self.destinatario} - {self.get_status_display()}"

    def preencher_organizacao(self):
        """
        D18: completa origem e organização responsável de uma notificação nova.

        - com parcela e sem origem: origem PARCELA;
        - sem imobiliária informada: a do contrato da parcela (contexto que
          disparou), exceto para as origens SISTEMA e CONTABILIDADE;
        - SISTEMA: nunca tem organização;
        - imobiliária sem contabilidade: a contabilidade da imobiliária.
        Chamado no ``save()`` de criação; ``bulk_create`` deve chamar antes.
        """
        if self.parcela_id and not self.origem:
            self.origem = OrigemNotificacao.PARCELA
        if self.origem == OrigemNotificacao.SISTEMA:
            self.imobiliaria = None
            self.contabilidade = None
            return
        if (self.imobiliaria_id is None and self.parcela_id
                and self.origem != OrigemNotificacao.CONTABILIDADE):
            self.imobiliaria_id = self.parcela.contrato.imobiliaria_id
        if self.imobiliaria_id and self.contabilidade_id is None:
            self.contabilidade_id = self.imobiliaria.contabilidade_id

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.preencher_organizacao()
        super().save(*args, **kwargs)

    def marcar_como_enviada(self, external_id=''):
        """Marca a notificação como enviada, armazenando o ID externo se fornecido."""
        from .modo_teste import destino_para_registro
        self.status = StatusNotificacao.ENVIADA
        self.data_envio = timezone.now()
        if external_id:
            self.external_id = external_id
        self.modo_teste, self.destino_efetivo = destino_para_registro(
            self.tipo, self.destinatario
        )
        self.save()

    def marcar_erro(self, mensagem_erro):
        """Marca a notificação com erro"""
        self.status = StatusNotificacao.ERRO
        self.erro_mensagem = mensagem_erro
        self.tentativas += 1
        self.save()

    def marcar_bloqueada(self, motivo):
        """Envio bloqueado pelo modo de teste (sem destinatário de teste)."""
        self.status = StatusNotificacao.BLOQUEADA
        self.erro_mensagem = str(motivo)
        self.modo_teste = True
        self.destino_efetivo = ''
        self.save()

    def registrar_falha(self, erro):
        """Bloqueio do modo de teste vira BLOQUEADA; qualquer outra falha, ERRO."""
        from .modo_teste import EnvioBloqueadoModoTeste
        if isinstance(erro, EnvioBloqueadoModoTeste):
            self.marcar_bloqueada(erro)
        else:
            self.marcar_erro(str(erro))


class TipoGatilho(models.TextChoices):
    """Momento de disparo em relação ao vencimento da parcela"""
    ANTES_VENCIMENTO = 'ANTES', 'Dias antes do vencimento'
    APOS_VENCIMENTO = 'APOS', 'Dias após o vencimento (inadimplência)'


class TipoTemplate(models.TextChoices):
    """Tipos de templates disponíveis"""
    BOLETO_CRIADO = 'BOLETO_CRIADO', 'Boleto Criado'
    BOLETO_5_DIAS = 'BOLETO_5_DIAS', 'Boleto - 5 dias para vencer'
    BOLETO_VENCE_AMANHA = 'BOLETO_VENCE_AMANHA', 'Boleto - Vence amanhã'
    BOLETO_VENCEU_ONTEM = 'BOLETO_VENCEU_ONTEM', 'Boleto - Venceu ontem'
    BOLETO_VENCIDO = 'BOLETO_VENCIDO', 'Boleto Vencido'
    PAGAMENTO_CONFIRMADO = 'PAGAMENTO_CONFIRMADO', 'Pagamento Confirmado'
    CONTRATO_CRIADO = 'CONTRATO_CRIADO', 'Contrato Criado'
    LEMBRETE_PARCELA = 'LEMBRETE_PARCELA', 'Lembrete de Parcela'
    RELATORIO_MENSAL = 'RELATORIO_MENSAL', 'Relatório Mensal'
    RELATORIO_SEMANAL = 'RELATORIO_SEMANAL', 'Relatório Semanal'
    GESTAO_RELATORIO_MENSAL = 'gestao-relatorio-mensal', 'Gestão — Relatório Mensal'
    GESTAO_RELATORIO_SEMANAL = 'gestao-relatorio-semanal', 'Gestão — Relatório Semanal'
    CUSTOM = 'CUSTOM', 'Personalizado'


class TemplateNotificacao(TimeStampedModel):
    """Templates para notificações com suporte a TAGs %%TAG%%"""

    TAGS_DISPONIVEIS = """
    TAGs disponíveis para uso nos templates:

    DADOS DO COMPRADOR:
    %%NOMECOMPRADOR%% - Nome completo do comprador
    %%CPFCOMPRADOR%% - CPF do comprador
    %%CNPJCOMPRADOR%% - CNPJ do comprador (se PJ)
    %%EMAILCOMPRADOR%% - E-mail do comprador
    %%TELEFONECOMPRADOR%% - Telefone do comprador
    %%CELULARCOMPRADOR%% - Celular do comprador
    %%ENDERECOCOMPRADOR%% - Endereço completo do comprador

    DADOS DA IMOBILIÁRIA:
    %%NOMEIMOBILIARIA%% - Nome da imobiliária
    %%CNPJIMOBILIARIA%% - CNPJ da imobiliária
    %%TELEFONEIMOBILIARIA%% - Telefone da imobiliária
    %%EMAILIMOBILIARIA%% - E-mail da imobiliária

    DADOS DO CONTRATO:
    %%NUMEROCONTRATO%% - Número do contrato
    %%DATACONTRATO%% - Data do contrato
    %%VALORTOTAL%% - Valor total do contrato
    %%TOTALPARCELAS%% - Total de parcelas

    DADOS DO IMÓVEL:
    %%IMOVEL%% - Identificação do imóvel
    %%LOTEAMENTO%% - Nome do loteamento
    %%ENDERECOIMOVEL%% - Endereço do imóvel

    DADOS DA PARCELA:
    %%PARCELA%% - Número da parcela (ex: 5/24)
    %%NUMEROPARCELA%% - Apenas o número da parcela
    %%VALORPARCELA%% - Valor da parcela
    %%DATAVENCIMENTO%% - Data de vencimento
    %%DIASATRASO%% - Dias de atraso (se vencida)
    %%VALORJUROS%% - Valor dos juros
    %%VALORMULTA%% - Valor da multa
    %%VALORTOTALPARCELA%% - Valor total (parcela + juros + multa)

    DADOS DO BOLETO:
    %%NOSSONUMERO%% - Nosso número do boleto
    %%LINHADIGITAVEL%% - Linha digitável do boleto
    %%CODIGOBARRAS%% - Código de barras
    %%STATUSBOLETO%% - Status do boleto
    %%VALORBOLETO%% - Valor do boleto
    %%PIXCOPIACOLA%% - Código PIX copia-e-cola (boleto híbrido)

    DADOS DO SISTEMA:
    %%DATAATUAL%% - Data atual
    %%HORAATUAL%% - Hora atual
    %%LINKBOLETO%% - Link para visualizar/baixar o boleto (página pública)

    BLOCOS CONDICIONAIS:
    %%SE_TAG%%...%%FIM_TAG%% - O conteúdo só aparece se a TAG tiver valor.
    Ex: %%SE_PIXCOPIACOLA%%Pague com PIX: %%PIXCOPIACOLA%%%%FIM_PIXCOPIACOLA%%

    RELATÓRIO SEMANAL (RELATORIO_SEMANAL):
    %%NOMEIMOBILIARIA%% - Nome da imobiliária
    %%PERIODORELATORIO%% - Período (ex: 14/04/2025 a 20/04/2025)
    %%QTDRECEBIMENTOS%% - Quantidade de pagamentos recebidos na semana
    %%VALORRECEBIMENTOS%% - Valor total recebido na semana (R$)
    %%QTDINADIMPLENTES%% - Quantidade de parcelas vencidas em aberto
    %%VALORINADIMPLENTES%% - Valor total inadimplente (R$)
    %%QTDAVENCER%% - Quantidade de parcelas a vencer nos próximos 7 dias
    %%VALORAVENCER%% - Valor a vencer nos próximos 7 dias (R$)
    %%DATAATUAL%% - Data de geração do relatório

    RELATÓRIO MENSAL (RELATORIO_MENSAL):
    %%NOMECONTABILIDADE%% - Nome da contabilidade destinatária
    %%MESREFERENCIA%% - Mês de referência (ex: março/2025)
    %%PERIODORELATORIO%% - Período completo (ex: 01/03/2025 a 31/03/2025)
    %%QTDCONTRATOSATIVOS%% - Total de contratos ativos (todas as imobiliárias)
    %%QTDRECEBIMENTOS%% - Total de recebimentos no mês
    %%VALORRECEBIMENTOS%% - Valor total recebido no mês (R$)
    %%QTDINADIMPLENTES%% - Total de parcelas vencidas em aberto
    %%VALORINADIMPLENTES%% - Valor total inadimplente (R$)
    %%QTDREAJUSTES%% - Reajustes aplicados no mês
    %%TABELAIMOBILIARIAS%% - Tabela HTML com resumo por imobiliária
    %%DATAATUAL%% - Data de geração do relatório
    """

    nome = models.CharField(max_length=100, verbose_name='Nome do Template')
    codigo = models.CharField(
        max_length=30,
        choices=TipoTemplate.choices,
        default=TipoTemplate.CUSTOM,
        verbose_name='Tipo do Template'
    )
    tipo = models.CharField(
        max_length=20,
        choices=TipoNotificacao.choices,
        null=True,
        blank=True,
        verbose_name='Canal de Envio',
        help_text='Legado — canal determinado automaticamente pelos campos preenchidos'
    )
    assunto = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Assunto (E-mail)',
        help_text='Assunto do e-mail. Suporta TAGs como %%NOMECOMPRADOR%%'
    )
    corpo = models.TextField(
        blank=True,
        verbose_name='Corpo SMS',
        help_text='Texto para SMS (máx. 255 caracteres). Use TAGs como %%NOMECOMPRADOR%%.'
    )
    corpo_html = models.TextField(
        blank=True,
        verbose_name='Corpo E-mail (HTML)',
        help_text='Conteúdo HTML do e-mail. Suporta TAGs %%TAG%%.'
    )
    corpo_whatsapp = models.TextField(
        blank=True,
        verbose_name='Corpo WhatsApp',
        help_text='Texto para mensagem WhatsApp. Suporta TAGs %%TAG%%.'
    )
    corpo_whatsapp_interativo = models.JSONField(
        null=True,
        blank=True,
        verbose_name='WhatsApp Interativo (botões)',
        help_text=(
            'Opcional — substitui "Corpo WhatsApp" em provedores que suportam botões. '
            'Schema: {"title": "...", "body": "... %%TAG%%", "footer": "...", '
            '"buttons": [{"id": "btn1", "title": "Texto"}, ...]} (máx. 3 botões).'
        ),
    )

    # Configurações
    imobiliaria = models.ForeignKey(
        'core.Imobiliaria',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='templates_notificacao',
        verbose_name='Imobiliária',
        help_text='Deixe vazio para template global'
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Template de Notificação'
        verbose_name_plural = 'Templates de Notificação'
        ordering = ['codigo', 'nome']
        unique_together = [['codigo', 'imobiliaria']]

    def __str__(self):
        canais = []
        if self.tem_email:
            canais.append('Email')
        if self.tem_sms:
            canais.append('SMS')
        if self.tem_whatsapp:
            canais.append('WA')
        canal_str = '+'.join(canais) if canais else 'sem canal'
        return f"{self.nome} ({canal_str})"

    @property
    def tem_email(self):
        return bool(self.corpo_html or self.assunto)

    @property
    def tem_sms(self):
        return bool(self.corpo)

    @property
    def tem_whatsapp(self):
        return bool(self.corpo_whatsapp or self.corpo_whatsapp_interativo)

    @property
    def tem_whatsapp_interativo(self):
        return bool(self.corpo_whatsapp_interativo)

    def renderizar_interativo(self, contexto):
        """
        Renderiza o campo corpo_whatsapp_interativo substituindo TAGs.

        Returns:
            dict | None: payload pronto para _enviar_evolution_interativo, ou None se
                         o campo não estiver preenchido.
        """
        if not self.corpo_whatsapp_interativo:
            return None
        import copy
        payload = copy.deepcopy(self.corpo_whatsapp_interativo)
        for tag, valor in contexto.items():
            placeholder = f"%%{tag}%%"
            valor_str = str(valor) if valor is not None else ''
            for chave in ('title', 'body', 'footer'):
                if chave in payload and isinstance(payload[chave], str):
                    payload[chave] = payload[chave].replace(placeholder, valor_str)
        return payload

    def renderizar(self, contexto):
        """
        Renderiza o template substituindo TAGs pelo contexto.

        Suporta blocos condicionais %%SE_TAG%%...%%FIM_TAG%%: o conteúdo do
        bloco só permanece se contexto['TAG'] tiver valor não-vazio (ex:
        %%SE_PIXCOPIACOLA%%Pague com PIX: %%PIXCOPIACOLA%%%%FIM_PIXCOPIACOLA%%).

        Returns:
            tuple: (assunto, corpo_sms, corpo_html, corpo_whatsapp) — todos renderizados
        """
        import re

        def processar_condicionais(texto):
            if not texto or '%%SE_' not in texto:
                return texto

            def repl(m):
                tag, conteudo = m.group(1), m.group(2)
                return conteudo if str(contexto.get(tag) or '').strip() else ''

            return re.sub(r'%%SE_(\w+)%%(.*?)%%FIM_\1%%', repl, texto, flags=re.DOTALL)

        assunto_r = processar_condicionais(self.assunto or '')
        corpo_r = processar_condicionais(self.corpo or '')
        corpo_html_r = processar_condicionais(self.corpo_html or '')
        corpo_whatsapp_r = processar_condicionais(self.corpo_whatsapp or '')

        for tag, valor in contexto.items():
            placeholder = f"%%{tag}%%"
            valor_str = str(valor) if valor is not None else ''
            assunto_r = assunto_r.replace(placeholder, valor_str)
            corpo_r = corpo_r.replace(placeholder, valor_str)
            if corpo_html_r:
                corpo_html_r = corpo_html_r.replace(placeholder, valor_str)
            if corpo_whatsapp_r:
                corpo_whatsapp_r = corpo_whatsapp_r.replace(placeholder, valor_str)

        return assunto_r, corpo_r, corpo_html_r, corpo_whatsapp_r

    @classmethod
    def get_template(cls, codigo, imobiliaria=None, tipo=None):
        """
        Busca o template mais específico disponível.
        Prioriza template da imobiliária, depois template global.
        O parâmetro `tipo` é mantido apenas para compatibilidade — é ignorado.
        """
        # Primeiro tenta template específico da imobiliária
        if imobiliaria:
            template = cls.objects.filter(
                codigo=codigo,
                imobiliaria=imobiliaria,
                ativo=True
            ).first()
            if template:
                return template

        # Senão, busca template global
        return cls.objects.filter(
            codigo=codigo,
            imobiliaria__isnull=True,
            ativo=True
        ).first()


class RegraNotificacao(TimeStampedModel):
    """
    N-03: Régua de cobrança configurável.

    Cada regra define um gatilho (X dias antes/após o vencimento), o canal
    (e-mail, SMS ou WhatsApp) e, opcionalmente, um template customizado.
    Quando existem regras ativas, as tarefas de notificação usam a régua
    em vez dos valores padrão de settings.
    """
    nome = models.CharField(max_length=100, verbose_name='Nome da Regra')
    ativo = models.BooleanField(default=True, verbose_name='Ativa')
    tipo_gatilho = models.CharField(
        max_length=5,
        choices=TipoGatilho.choices,
        verbose_name='Gatilho',
        help_text='Momento de envio em relação ao vencimento da parcela',
    )
    dias_offset = models.PositiveIntegerField(
        verbose_name='Dias',
        help_text='Número de dias antes/após o vencimento para disparar',
    )
    tipo_notificacao = models.CharField(
        max_length=10,
        choices=TipoNotificacao.choices,
        default=TipoNotificacao.EMAIL,
        verbose_name='Canal',
    )
    template = models.ForeignKey(
        TemplateNotificacao,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='regras',
        verbose_name='Template',
        help_text='Deixe vazio para usar a mensagem padrão do sistema',
    )

    class Meta:
        verbose_name = 'Regra de Notificação'
        verbose_name_plural = 'Régua de Notificação'
        ordering = ['tipo_gatilho', 'dias_offset']
        unique_together = [['tipo_gatilho', 'dias_offset', 'tipo_notificacao']]

    def __str__(self):
        sinal = '−' if self.tipo_gatilho == TipoGatilho.ANTES_VENCIMENTO else '+'
        return f"{self.nome} (D{sinal}{self.dias_offset} · {self.get_tipo_notificacao_display()})"


# =============================================================================
# CHATBOT WHATSAPP — Sessão de Conversa
# =============================================================================

class SessaoConversaWhatsApp(TimeStampedModel):
    """
    Sessão de conversa do comprador com o bot WhatsApp.

    O estado e o contexto temporário (parcelas selecionadas, tentativas de CPF, etc.)
    são armazenados em ``estado`` e ``dados`` (JSONField).
    """

    INICIO = 'INICIO'
    AGUARDA_CPF = 'AGUARDA_CPF'
    MENU = 'MENU'
    AGUARDA_SELECAO_BOLETO = 'AGUARDA_SELECAO_BOLETO'
    AGUARDA_COMPROVANTE = 'AGUARDA_COMPROVANTE'
    ENCERRADA = 'ENCERRADA'

    ESTADOS = [
        (INICIO, 'Aguardando identificação'),
        (AGUARDA_CPF, 'Aguardando CPF'),
        (MENU, 'Menu principal'),
        (AGUARDA_SELECAO_BOLETO, 'Aguardando seleção de boleto'),
        (AGUARDA_COMPROVANTE, 'Aguardando comprovante'),
        (ENCERRADA, 'Encerrada'),
    ]

    comprador = models.ForeignKey(
        'core.Comprador',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='sessoes_whatsapp',
        verbose_name='Comprador',
    )
    numero_whatsapp = models.CharField(
        max_length=30,
        verbose_name='Número WhatsApp',
        help_text='E.164 sem "+", ex: 5511999999999',
        db_index=True,
    )
    instancia = models.CharField(
        max_length=100,
        verbose_name='Instância Evolution API',
    )
    estado = models.CharField(
        max_length=30,
        choices=ESTADOS,
        default=INICIO,
        verbose_name='Estado',
    )
    dados = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='Dados de contexto',
        help_text='Contexto temporário: ids de parcelas exibidas, tentativas, etc.',
    )
    ativo = models.BooleanField(
        default=True,
        verbose_name='Ativo',
        db_index=True,
    )

    class Meta:
        verbose_name = 'Sessão de Conversa WhatsApp'
        verbose_name_plural = 'Sessões de Conversa WhatsApp'
        indexes = [
            models.Index(fields=['numero_whatsapp', 'ativo']),
        ]

    def __str__(self):
        comp = self.comprador.nome if self.comprador_id else self.numero_whatsapp
        return f"Sessão {comp} — {self.get_estado_display()}"

    def encerrar(self):
        self.estado = self.ENCERRADA
        self.ativo = False
        self.save(update_fields=['estado', 'ativo'])


# =============================================================================
# D35 (HU-19) — Atendimento humano no WhatsApp
# =============================================================================

class SituacaoAtendimento(models.TextChoices):
    """
    Situações do contato com a imobiliária. ``AUTOMATICO`` é a situação de
    quem não tem atendimento aberto (o robô responde); as transições válidas
    estão em ``notificacoes.atendimento_whatsapp.TRANSICOES``.
    """
    AUTOMATICO = 'AUTOMATICO', 'Atendimento automático'
    AGUARDANDO = 'AGUARDANDO', 'Aguardando atendente'
    EM_ATENDIMENTO = 'EM_ATENDIMENTO', 'Em atendimento'
    ENCERRADO = 'ENCERRADO', 'Encerrado'


SITUACOES_ABERTAS = (SituacaoAtendimento.AGUARDANDO, SituacaoAtendimento.EM_ATENDIMENTO)


class UltimaInteracaoAtendimento(models.TextChoices):
    """
    D35 (rev. 2): quem falou por último num atendimento aberto. Mensagem do
    comprador → ``COMPRADOR`` (a equipe deve responder); resposta registrada
    pela equipe na tela → ``EQUIPE`` (aguarda o comprador). Só "em atendimento,
    aguardando o comprador" é encerrado por inatividade.
    """
    COMPRADOR = 'COMPRADOR', 'Comprador'
    EQUIPE = 'EQUIPE', 'Equipe'


class JustificativaEncerramento(models.TextChoices):
    """D35 (rev. 2): motivo do encerramento manual (obrigatório para quem aguarda atendente)."""
    SOLICITACAO_INDEVIDA = 'SOLICITACAO_INDEVIDA', 'Solicitação indevida'
    RESOLVIDO_OUTRO_CANAL = 'RESOLVIDO_OUTRO_CANAL', 'Problema resolvido por outro canal'
    DUPLICADO = 'DUPLICADO', 'Atendimento duplicado'
    DESISTENCIA = 'DESISTENCIA', 'Desistência do comprador'
    TESTE = 'TESTE', 'Mensagem de teste'
    OUTROS = 'OUTROS', 'Outros'


class AtendimentoWhatsAppQuerySet(models.QuerySet):
    def abertos(self):
        return self.filter(situacao__in=SITUACOES_ABERTAS)

    def aguardando_resposta(self):
        """D35 (rev. 2): aguardando atendente ou em atendimento aguardando a equipe."""
        return self.filter(
            models.Q(situacao=SituacaoAtendimento.AGUARDANDO)
            | models.Q(situacao=SituacaoAtendimento.EM_ATENDIMENTO,
                       ultima_interacao=UltimaInteracaoAtendimento.COMPRADOR))

    def aguardando_comprador(self):
        """D35 (rev. 2): em atendimento, a equipe falou por último."""
        return self.filter(situacao=SituacaoAtendimento.EM_ATENDIMENTO,
                           ultima_interacao=UltimaInteracaoAtendimento.EQUIPE)


class AtendimentoWhatsApp(TimeStampedModel):
    """
    D35 (HU-19): pedido de atendimento humano feito pelo comprador no WhatsApp.

    A chave do atendimento é imobiliária + canal (configuração de WhatsApp que
    recebeu a mensagem) + telefone do comprador: enquanto houver um atendimento
    aberto (aguardando atendente ou em atendimento) para essa chave, o robô não
    responde àquele contato e as mensagens ficam registradas para o atendente.
    Só um atendimento aberto por chave (restrição no banco).
    """

    MOTIVO_MANUAL = 'MANUAL'
    MOTIVO_INATIVIDADE = 'INATIVIDADE'
    MOTIVOS_ENCERRAMENTO = [
        (MOTIVO_MANUAL, 'Encerrado pelo atendente'),
        (MOTIVO_INATIVIDADE, 'Encerrado por inatividade'),
    ]

    imobiliaria = models.ForeignKey(
        'core.Imobiliaria', on_delete=models.PROTECT,
        related_name='atendimentos_whatsapp', verbose_name='Imobiliária',
    )
    configuracao = models.ForeignKey(
        'notificacoes.ConfiguracaoWhatsApp', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='atendimentos',
        verbose_name='Canal (configuração de WhatsApp)',
    )
    numero_whatsapp = models.CharField(
        max_length=30, db_index=True, verbose_name='Número WhatsApp',
    )
    comprador = models.ForeignKey(
        'core.Comprador', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='atendimentos_whatsapp', verbose_name='Comprador',
    )
    contrato = models.ForeignKey(
        'contratos.Contrato', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='atendimentos_whatsapp', verbose_name='Contrato',
    )
    situacao = models.CharField(
        max_length=20, choices=SituacaoAtendimento.choices,
        default=SituacaoAtendimento.AGUARDANDO, db_index=True, verbose_name='Situação',
    )
    responsavel = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='atendimentos_whatsapp', verbose_name='Responsável',
    )
    solicitado_em = models.DateTimeField(default=timezone.now, verbose_name='Solicitado em')
    assumido_em = models.DateTimeField(null=True, blank=True, verbose_name='Assumido em')
    encerrado_em = models.DateTimeField(null=True, blank=True, verbose_name='Encerrado em')
    motivo_encerramento = models.CharField(
        max_length=20, choices=MOTIVOS_ENCERRAMENTO, blank=True, default='',
        verbose_name='Motivo do encerramento',
    )
    retomado_em = models.DateTimeField(
        null=True, blank=True, verbose_name='Atendimento automático retomado em',
    )
    ultima_atividade_em = models.DateTimeField(
        default=timezone.now, db_index=True, verbose_name='Última atividade',
        help_text='Mensagem do comprador ou ação da equipe; base do encerramento por inatividade.',
    )
    ultima_interacao = models.CharField(
        max_length=10, choices=UltimaInteracaoAtendimento.choices,
        default=UltimaInteracaoAtendimento.COMPRADOR, verbose_name='Última interação de',
        help_text='Comprador: a equipe deve responder (não encerra por inatividade). '
                  'Equipe: aguarda o comprador (encerra por inatividade).',
    )
    justificativa_encerramento = models.CharField(
        max_length=30, choices=JustificativaEncerramento.choices, blank=True, default='',
        verbose_name='Justificativa do encerramento',
    )
    justificativa_texto = models.CharField(
        max_length=500, blank=True, default='', verbose_name='Detalhe da justificativa',
    )

    objects = AtendimentoWhatsAppQuerySet.as_manager()

    class Meta:
        verbose_name = 'Atendimento WhatsApp'
        verbose_name_plural = 'Atendimentos WhatsApp'
        ordering = ['solicitado_em', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['imobiliaria', 'configuracao', 'numero_whatsapp'],
                condition=models.Q(situacao__in=['AGUARDANDO', 'EM_ATENDIMENTO']),
                name='atendimento_wa_um_aberto_por_contato',
            ),
        ]

    def __str__(self):
        nome = self.comprador.nome if self.comprador_id else self.numero_whatsapp
        return f'Atendimento {nome} — {self.get_situacao_display()}'

    @property
    def aberto(self):
        return self.situacao in SITUACOES_ABERTAS

    @property
    def situacao_contato(self):
        """Situação do contato: depois de retomado, volta ao automático."""
        if self.situacao == SituacaoAtendimento.ENCERRADO and self.retomado_em:
            return SituacaoAtendimento.AUTOMATICO
        return self.situacao

    @property
    def aguardando_comprador(self):
        return (self.situacao == SituacaoAtendimento.EM_ATENDIMENTO
                and self.ultima_interacao == UltimaInteracaoAtendimento.EQUIPE)

    @property
    def descricao_situacao(self):
        """Situação com o lado que deve responder (em atendimento)."""
        if self.situacao != SituacaoAtendimento.EM_ATENDIMENTO:
            return self.get_situacao_display()
        if self.aguardando_comprador:
            return 'Em atendimento, aguardando o comprador'
        return 'Em atendimento, aguardando a equipe'


class EventoAtendimentoWhatsApp(models.Model):
    """D35: histórico de cada atendimento (quem, quando, de/para, responsável)."""

    SOLICITADO = 'SOLICITADO'
    ASSUMIDO = 'ASSUMIDO'
    TRANSFERIDO = 'TRANSFERIDO'
    ENCERRADO_MANUAL = 'ENCERRADO_MANUAL'
    ENCERRADO_INATIVIDADE = 'ENCERRADO_INATIVIDADE'
    RETOMADO_AUTOMATICO = 'RETOMADO_AUTOMATICO'
    RESPOSTA_REGISTRADA = 'RESPOSTA_REGISTRADA'
    TIPOS = [
        (SOLICITADO, 'Atendimento solicitado pelo comprador'),
        (ASSUMIDO, 'Atendimento assumido'),
        (TRANSFERIDO, 'Atendimento transferido'),
        (ENCERRADO_MANUAL, 'Encerrado pelo atendente'),
        (ENCERRADO_INATIVIDADE, 'Encerrado por inatividade'),
        (RETOMADO_AUTOMATICO, 'Atendimento automático retomado'),
        (RESPOSTA_REGISTRADA, 'Resposta ao comprador registrada'),
    ]

    atendimento = models.ForeignKey(
        AtendimentoWhatsApp, on_delete=models.CASCADE, related_name='eventos',
        verbose_name='Atendimento',
    )
    tipo = models.CharField(max_length=30, choices=TIPOS, verbose_name='Evento')
    de_situacao = models.CharField(
        max_length=20, choices=SituacaoAtendimento.choices, verbose_name='De',
    )
    para_situacao = models.CharField(
        max_length=20, choices=SituacaoAtendimento.choices, verbose_name='Para',
    )
    usuario = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='Feito por',
        help_text='Vazio: o próprio comprador ou o sistema.',
    )
    responsavel_anterior = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='Responsável anterior',
    )
    responsavel = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+', verbose_name='Responsável',
    )
    justificativa = models.CharField(
        max_length=30, choices=JustificativaEncerramento.choices, blank=True, default='',
        verbose_name='Justificativa',
    )
    observacao = models.CharField(
        max_length=500, blank=True, default='', verbose_name='Observação',
    )
    criado_em = models.DateTimeField(default=timezone.now, verbose_name='Quando')

    class Meta:
        verbose_name = 'Evento de atendimento WhatsApp'
        verbose_name_plural = 'Eventos de atendimento WhatsApp'
        ordering = ['criado_em', 'id']

    def __str__(self):
        return f'{self.get_tipo_display()} ({self.criado_em:%d/%m/%Y %H:%M})'


class MensagemAtendimentoWhatsApp(models.Model):
    """D35: mensagem recebida do comprador enquanto o robô está pausado."""

    atendimento = models.ForeignKey(
        AtendimentoWhatsApp, on_delete=models.CASCADE, related_name='mensagens',
        verbose_name='Atendimento',
    )
    tipo = models.CharField(max_length=10, default='text', verbose_name='Tipo')
    texto = models.TextField(blank=True, default='', verbose_name='Texto')
    recebida_em = models.DateTimeField(default=timezone.now, verbose_name='Recebida em')

    class Meta:
        verbose_name = 'Mensagem de atendimento WhatsApp'
        verbose_name_plural = 'Mensagens de atendimento WhatsApp'
        ordering = ['recebida_em', 'id']


# =============================================================================
# PROXY — Fila de Comprovantes Pendentes (C-11)
# =============================================================================

class ComprovantePendente(Notificacao):
    """
    Proxy de Notificacao filtrado para comprovantes enviados via WhatsApp
    aguardando revisão manual (status=PENDENTE, assunto contém 'Comprovante recebido').
    """

    class Meta:
        proxy = True
        verbose_name = 'Comprovante Pendente'
        verbose_name_plural = 'Comprovantes Pendentes de Revisão'
