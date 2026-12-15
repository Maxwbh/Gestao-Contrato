"""
Modelos de Contratos de Venda de Imóveis

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
"""
from django.db import models, transaction
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.utils import timezone
from decimal import Decimal
import logging

from dateutil.relativedelta import relativedelta
from core.models import TimeStampedModel, Imovel, Comprador, Imobiliaria, MetodoCobranca

logger = logging.getLogger(__name__)


class TipoCorrecao(models.TextChoices):
    """Tipos de correção monetária disponíveis"""
    IPCA = 'IPCA', 'IPCA - Índice de Preços ao Consumidor Amplo'
    IGPM = 'IGPM', 'IGP-M - Índice Geral de Preços do Mercado'
    INCC = 'INCC', 'INCC - Índice Nacional de Custo da Construção'
    IGPDI = 'IGPDI', 'IGP-DI - Índice Geral de Preços - Disponibilidade Interna'
    INPC = 'INPC', 'INPC - Índice Nacional de Preços ao Consumidor'
    TR = 'TR', 'TR - Taxa Referencial'
    SELIC = 'SELIC', 'SELIC - Taxa Básica de Juros'
    FIXO = 'FIXO', 'Valor Fixo (sem correção)'


class IndiceReajuste(TimeStampedModel):
    """Modelo para armazenar os índices de reajuste mensais"""

    tipo_indice = models.CharField(
        max_length=10,
        choices=[
            ('IPCA', 'IPCA - Índice de Preços ao Consumidor Amplo'),
            ('IGPM', 'IGP-M - Índice Geral de Preços do Mercado'),
            ('INCC', 'INCC - Índice Nacional de Custo da Construção'),
            ('IGPDI', 'IGP-DI - Índice Geral de Preços - Disponibilidade Interna'),
            ('INPC', 'INPC - Índice Nacional de Preços ao Consumidor'),
            ('TR', 'TR - Taxa Referencial'),
            ('SELIC', 'SELIC - Taxa Básica de Juros'),
        ],
        verbose_name='Tipo de Índice'
    )
    ano = models.PositiveIntegerField(
        verbose_name='Ano',
        validators=[MinValueValidator(1990), MaxValueValidator(2100)]
    )
    mes = models.PositiveIntegerField(
        verbose_name='Mês',
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    valor = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        verbose_name='Valor (%)',
        help_text='Valor percentual do índice no mês'
    )
    valor_acumulado_ano = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name='Acumulado no Ano (%)',
        help_text='Valor acumulado desde janeiro do ano corrente'
    )
    valor_acumulado_12m = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name='Acumulado 12 meses (%)',
        help_text='Valor acumulado nos últimos 12 meses'
    )
    numero_indice = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        verbose_name='Número Índice (IBGE/FGV)',
        help_text=(
            'Número índice acumulado publicado pelo IBGE (IPCA) ou FGV (IGPM). '
            'Permite cálculo exato: acumulado = C(fim) / C(mês anterior ao início) − 1. '
            'Quando disponível, tem prioridade sobre o produto das variações mensais.'
        ),
    )
    fonte = models.CharField(
        max_length=100,
        blank=True,
        default='',
        verbose_name='Fonte',
        help_text='Fonte dos dados (ex: IBGE, BCB, FGV)'
    )
    data_importacao = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Data de Importação',
        help_text='Data em que o dado foi importado automaticamente'
    )

    class Meta:
        verbose_name = 'Índice de Reajuste'
        verbose_name_plural = 'Índices de Reajuste'
        ordering = ['-ano', '-mes', 'tipo_indice']
        unique_together = ['tipo_indice', 'ano', 'mes']
        indexes = [
            models.Index(fields=['tipo_indice', 'ano', 'mes']),
            models.Index(fields=['ano', 'mes']),
        ]
        # D14 (HU-15): além das padrão view/add/change/delete_indicereajuste.
        permissions = [
            ('importar_indice', 'Pode importar índices das APIs oficiais'),
            ('retificar_indice', 'Pode retificar índice já utilizado em reajuste'),
        ]

    def __str__(self):
        meses = ['', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun',
                 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
        return f"{self.tipo_indice} - {meses[self.mes]}/{self.ano}: {self.valor}%"

    # Grafias alternativas de `Reajuste.indice_tipo` para o mesmo índice.
    _GRAFIAS_TIPO = {'IGPM': ['IGPM', 'IGP-M'], 'IGPDI': ['IGPDI', 'IGP-DI']}

    def reajustes_que_utilizam(self):
        """D14: reajustes APLICADOS cujo período de referência usa este mês.

        O acumulado do período usa os meses de `periodo_referencia_inicio` a
        `periodo_referencia_fim` e, pelo método do número-índice, também o mês
        imediatamente anterior ao início (C(fim) / C(mês anterior) − 1). Por
        isso o mês conta como utilizado de (início − 1 mês) até o fim.
        Reajustes antigos sem período de referência gravado não entram.
        """
        from datetime import date
        from financeiro.models import Reajuste
        inicio_mes = date(self.ano, self.mes, 1)
        return (Reajuste.objects
                .filter(aplicado=True,
                        indice_tipo__in=self._GRAFIAS_TIPO.get(self.tipo_indice, [self.tipo_indice]),
                        periodo_referencia_inicio__lt=inicio_mes + relativedelta(months=2),
                        periodo_referencia_fim__gte=inicio_mes)
                .select_related('contrato'))

    @property
    def utilizado_em_reajuste(self):
        return self.reajustes_que_utilizam().exists()

    @property
    def mes_nome(self):
        """Retorna o nome do mês"""
        meses = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
                 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']
        return meses[self.mes]

    @property
    def periodo(self):
        """Retorna o período formatado (MM/AAAA)"""
        return f"{self.mes:02d}/{self.ano}"

    @classmethod
    def get_indice(cls, tipo_indice, ano, mes):
        """Busca um índice específico"""
        try:
            return cls.objects.get(tipo_indice=tipo_indice, ano=ano, mes=mes)
        except cls.DoesNotExist:
            return None

    @classmethod
    def get_acumulado_periodo(cls, tipo_indice, ano_inicio, mes_inicio, ano_fim, mes_fim):
        """Calcula o acumulado do índice num período de referência.

        Método 1 — número-índice IBGE/FGV (prioritário, mais preciso):
            acumulado = C(ano_fim, mes_fim) / C(mês_anterior_ao_início) − 1
            Fórmula: % Acumulado = C(MesFinal) / C(MesInicial) − 1
            onde MesInicial é o mês imediatamente anterior ao início do período.

        Método 2 — produto das variações mensais (fallback):
            Usado quando o número-índice não está disponível para os meses extremos.
        """
        from datetime import date
        from dateutil.relativedelta import relativedelta

        # ── Método 1: número-índice publicado ────────────────────────────────
        # "MesInicial" da fórmula = mês anterior ao início do período
        data_inicio = date(ano_inicio, mes_inicio, 1)
        mes_base = data_inicio - relativedelta(months=1)

        ci = cls.objects.filter(
            tipo_indice=tipo_indice, ano=mes_base.year, mes=mes_base.month,
        ).values_list('numero_indice', flat=True).first()

        cf = cls.objects.filter(
            tipo_indice=tipo_indice, ano=ano_fim, mes=mes_fim,
        ).values_list('numero_indice', flat=True).first()

        if ci and cf:
            return (Decimal(str(cf)) / Decimal(str(ci)) - 1) * 100

        # ── Método 2: produto das variações mensais (fallback) ────────────────
        indices = cls.objects.filter(
            tipo_indice=tipo_indice
        ).filter(
            models.Q(ano__gt=ano_inicio) |
            models.Q(ano=ano_inicio, mes__gte=mes_inicio)
        ).filter(
            models.Q(ano__lt=ano_fim) |
            models.Q(ano=ano_fim, mes__lte=mes_fim)
        ).order_by('ano', 'mes')

        if not indices.exists():
            return None

        acumulado = Decimal('1')
        for indice in indices:
            acumulado *= (1 + indice.valor / 100)

        return (acumulado - 1) * 100


class RetificacaoIndice(models.Model):
    """D14 (HU-15): histórico de retificação de índice já utilizado em reajuste.

    Guarda os valores antes e depois, quem e quando. O tipo/mês/ano ficam
    copiados para o histórico sobreviver mesmo se o índice deixar de existir.
    A retificação não recalcula parcelas: o recálculo segue o fluxo de
    reajuste (desfazer e reaplicar, ou alterar o percentual do reajuste).
    """
    indice = models.ForeignKey(
        IndiceReajuste, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='retificacoes', verbose_name='Índice')
    tipo_indice = models.CharField(max_length=10, verbose_name='Tipo de Índice')
    ano = models.PositiveIntegerField(verbose_name='Ano')
    mes = models.PositiveIntegerField(verbose_name='Mês')
    valor_anterior = models.DecimalField(
        max_digits=8, decimal_places=4, verbose_name='Valor anterior (%)')
    valor_novo = models.DecimalField(
        max_digits=8, decimal_places=4, verbose_name='Valor novo (%)')
    dados_anteriores = models.JSONField(default=dict, verbose_name='Dados anteriores')
    dados_novos = models.JSONField(default=dict, verbose_name='Dados novos')
    motivo = models.TextField(verbose_name='Motivo')
    reajustes_afetados = models.TextField(
        blank=True, verbose_name='Reajustes que usaram o índice',
        help_text='Contratos e ciclos que usaram o valor anterior (não recalculados).')
    usuario = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        verbose_name='Retificado por')
    data = models.DateTimeField(auto_now_add=True, verbose_name='Data da retificação')

    class Meta:
        verbose_name = 'Retificação de Índice'
        verbose_name_plural = 'Retificações de Índices'
        ordering = ['-data']

    def __str__(self):
        return (f'{self.tipo_indice} {self.mes:02d}/{self.ano}: '
                f'{self.valor_anterior}% → {self.valor_novo}%')


class UltimaConsultaIndice(models.Model):
    """HU-15: última tentativa de importação de cada índice pela tela.

    Uma linha por tipo de índice, sobrescrita a cada tentativa. Serve só para
    informar o operador (quando foi, o que aconteceu, a competência aguardada);
    não participa de cálculo e não altera índices nem parcelas.
    """
    IMPORTADO = 'importado'
    PUBLICACAO_PENDENTE = 'publicacao_pendente'
    ERRO_CONSULTA = 'erro_consulta'
    SEM_DADOS = 'sem_dados'
    ERRO = 'erro'
    SITUACOES = [
        (IMPORTADO, 'Importação concluída'),
        (PUBLICACAO_PENDENTE, 'Publicação pendente'),
        (ERRO_CONSULTA, 'Erro de consulta à fonte'),
        (SEM_DADOS, 'Fonte sem dados para o período'),
        (ERRO, 'Erro na importação'),
    ]

    tipo_indice = models.CharField(max_length=10, unique=True, verbose_name='Tipo de Índice')
    data = models.DateTimeField(verbose_name='Data da tentativa')
    situacao = models.CharField(max_length=20, choices=SITUACOES, verbose_name='Situação')
    competencia_aguardada = models.CharField(
        max_length=7, blank=True, verbose_name='Competência aguardada (MM/AAAA)')
    mensagem = models.TextField(blank=True, verbose_name='Mensagem')
    usuario = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        verbose_name='Usuário')

    class Meta:
        verbose_name = 'Última consulta de índice'
        verbose_name_plural = 'Últimas consultas de índices'

    def __str__(self):
        return f'{self.tipo_indice}: {self.get_situacao_display()} em {self.data:%d/%m/%Y %H:%M}'

    @property
    def falhou(self):
        return self.situacao in (self.ERRO_CONSULTA, self.SEM_DADOS, self.ERRO)


class StatusContrato(models.TextChoices):
    """Status possíveis do contrato"""
    ATIVO = 'ATIVO', 'Ativo'
    QUITADO = 'QUITADO', 'Quitado'
    CANCELADO = 'CANCELADO', 'Cancelado'
    SUSPENSO = 'SUSPENSO', 'Suspenso'


class TipoAmortizacao(models.TextChoices):
    """Sistema de amortização do contrato"""
    PRICE = 'PRICE', 'Tabela Price (PMT constante por ciclo)'
    SAC = 'SAC', 'SAC — Amortização Constante (PMT decrescente)'


def saldo_devedor_de_agregado(tipo_amortizacao, amort, valor):
    """Calcula saldo devedor a partir de valores já agregados pelo banco.

    Centraliza a lógica SAC vs. Price para evitar divergência entre
    calcular_saldo_devedor() (instância) e relatório em massa (query única).

    Args:
        tipo_amortizacao: TipoAmortizacao.SAC ou PRICE
        amort: Sum('amortizacao') do banco (pode ser None)
        valor: Sum('valor_atual') do banco (pode ser None)
    """
    if tipo_amortizacao == TipoAmortizacao.SAC:
        # amort=0.00 é válido (contrato quitando) — checar None, não falsiness
        saldo = amort if amort is not None else (valor or Decimal('0.00'))
    else:
        saldo = valor or Decimal('0.00')
    return saldo or Decimal('0.00')


class TipoPrestacao(models.TextChoices):
    """Tipos de prestação"""
    NORMAL = 'NORMAL', 'Normal'
    INTERMEDIARIA = 'INTERMEDIARIA', 'Intermediária'
    ENTRADA = 'ENTRADA', 'Entrada'


class Contrato(TimeStampedModel):
    """Modelo principal de Contrato de Venda de Imóvel"""

    # Relações principais
    imovel = models.ForeignKey(
        Imovel,
        on_delete=models.PROTECT,
        related_name='contratos',
        verbose_name='Imóvel'
    )
    comprador = models.ForeignKey(
        Comprador,
        on_delete=models.PROTECT,
        related_name='contratos',
        verbose_name='Comprador'
    )
    imobiliaria = models.ForeignKey(
        Imobiliaria,
        on_delete=models.PROTECT,
        related_name='contratos',
        verbose_name='Imobiliária/Beneficiário'
    )

    # Dados do Contrato
    numero_contrato = models.CharField(
        max_length=50,
        unique=True,
        verbose_name='Número do Contrato',
        help_text='Número único de identificação do contrato'
    )
    data_contrato = models.DateField(
        default=timezone.now,
        verbose_name='Data do Contrato'
    )
    data_primeiro_vencimento = models.DateField(
        verbose_name='Data do Primeiro Vencimento',
        help_text='Data de vencimento da primeira parcela'
    )

    # Valores
    valor_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
        verbose_name='Valor Total do Contrato'
    )
    valor_entrada = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Valor de Entrada',
        help_text='Valor pago como entrada (opcional)'
    )

    # Configurações de Parcelas
    numero_parcelas = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(360)],
        verbose_name='Número de Parcelas',
        help_text='Quantidade total de parcelas do contrato (máximo 360 meses = 30 anos)'
    )
    dia_vencimento = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        verbose_name='Dia de Vencimento',
        help_text='Dia do mês para vencimento das parcelas (1-31)'
    )

    # Prestações Intermediárias
    quantidade_intermediarias = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(30)],
        verbose_name='Quantidade de Intermediárias',
        help_text='Quantidade de prestações intermediárias (máximo 30)'
    )

    # Controle de Ciclo de Reajuste para Boletos
    ciclo_reajuste_atual = models.PositiveIntegerField(
        default=1,
        verbose_name='Ciclo de Reajuste Atual',
        help_text='Número do ciclo de reajuste atual (1 = meses 1-12, 2 = meses 13-24, etc.)'
    )
    ultimo_mes_boleto_gerado = models.PositiveIntegerField(
        default=0,
        verbose_name='Último Mês com Boleto Gerado',
        help_text='Número do último mês (relativo ao contrato) com boleto gerado'
    )
    bloqueio_boleto_reajuste = models.BooleanField(
        default=False,
        verbose_name='Boleto Bloqueado por Reajuste',
        help_text='Se True, a geração de boletos está bloqueada até aplicar o reajuste'
    )

    # Juros e Multa
    percentual_juros_mora = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('1.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        verbose_name='Juros de Mora (%)',
        help_text='Percentual de juros ao mês sobre o valor em atraso'
    )
    percentual_multa = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('2.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        verbose_name='Multa (%)',
        help_text='Percentual de multa sobre o valor em atraso'
    )

    # Correção Monetária
    tipo_correcao = models.CharField(
        max_length=10,
        choices=TipoCorrecao.choices,
        default=TipoCorrecao.IPCA,
        verbose_name='Tipo de Correção'
    )
    prazo_reajuste_meses = models.PositiveIntegerField(
        default=12,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
        verbose_name='Prazo para Reajuste (meses)',
        help_text='Intervalo em meses para aplicação do reajuste'
    )
    data_ultimo_reajuste = models.DateField(
        null=True,
        blank=True,
        verbose_name='Data do Último Reajuste'
    )
    reajuste_piso = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('0'))],
        verbose_name='Piso de Reajuste (%)',
        help_text='Percentual mínimo aplicado ao reajuste (ex: 0 para nunca aplicar deflação)'
    )
    reajuste_teto = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('0'))],
        verbose_name='Teto de Reajuste (%)',
        help_text='Percentual máximo aplicado ao reajuste (ex: 15 para limitar a 15%)'
    )
    spread_reajuste = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        null=True,
        blank=True,
        default=Decimal('0'),
        verbose_name='Spread de Reajuste (p.p.)',
        help_text='Pontos percentuais adicionados ao índice (ex: IPCA + 2 p.p. → spread=2.0000)'
    )
    tipo_correcao_fallback = models.CharField(
        max_length=10,
        choices=TipoCorrecao.choices,
        blank=True,
        verbose_name='Índice de Fallback',
        help_text='Índice substituto caso o principal seja extinto (ex: INPC se IGPM for extinto)'
    )

    # Cláusulas contratuais
    percentual_fruicao = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal('0.5000'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        verbose_name='Taxa de Fruição (% a.m.)',
        help_text='Percentual mensal de fruição em caso de rescisão (uso do imóvel pelo comprador)'
    )
    percentual_multa_rescisao_penal = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal('10.0000'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        verbose_name='Multa Penal de Rescisão (%)',
        help_text='Percentual de cláusula penal retido em caso de rescisão pelo comprador'
    )
    percentual_multa_rescisao_adm = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal('12.0000'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        verbose_name='Despesas Administrativas de Rescisão (%)',
        help_text='Percentual de despesas administrativas retido em caso de rescisão'
    )
    percentual_cessao = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal('3.0000'),
        validators=[MinValueValidator(Decimal('0')), MaxValueValidator(Decimal('100'))],
        verbose_name='Taxa de Cessão de Direitos (%)',
        help_text='Percentual cobrado sobre o valor atualizado para cessão de direitos a terceiros'
    )
    # Sistema de Amortização
    tipo_amortizacao = models.CharField(
        max_length=10,
        choices=TipoAmortizacao.choices,
        default=TipoAmortizacao.PRICE,
        verbose_name='Sistema de Amortização',
        help_text=(
            'Tabela Price: PMT constante por ciclo, juros decrescentes, amortização crescente. '
            'SAC: amortização constante, PMT e juros decrescentes a cada período.'
        )
    )

    # Parâmetros de Intermediárias
    intermediarias_reduzem_pmt = models.BooleanField(
        default=False,
        verbose_name='Intermediárias Reduzem PMT',
        help_text=(
            'Se marcado, o valor das intermediárias é deduzido do saldo '
            'financiado antes de calcular a parcela mensal. '
            'Se desmarcado, as intermediárias são amortizações extras sobre '
            'a parcela mensal cheia.'
        )
    )
    intermediarias_reajustadas = models.BooleanField(
        default=True,
        verbose_name='Intermediárias Reajustadas pelo Índice',
        help_text=(
            'Se marcado, as intermediárias têm o valor atualizado pelo mesmo '
            'índice (IPCA etc.) a cada ciclo de reajuste. '
            'Se desmarcado, o valor das intermediárias é fixo até o vencimento.'
        )
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=StatusContrato.choices,
        default=StatusContrato.ATIVO,
        verbose_name='Status'
    )

    # ============================================================
    # Configurações de Boleto do Contrato
    # Se usar_config_boleto_imobiliaria=True, usa valores da Imobiliária
    # Caso contrário, usa os valores definidos abaixo
    # ============================================================
    usar_config_boleto_imobiliaria = models.BooleanField(
        default=True,
        verbose_name='Usar Configurações da Imobiliária',
        help_text='Se marcado, usa as configurações de boleto da imobiliária'
    )

    # Conta Bancária padrão para este contrato
    conta_bancaria_padrao = models.ForeignKey(
        'core.ContaBancaria',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='contratos',
        verbose_name='Conta Bancária Padrão',
        help_text='Conta bancária para geração de boletos deste contrato'
    )

    # Método de cobrança escolhido para este contrato (deve estar habilitado
    # na imobiliária — ver Contrato.clean()).
    metodo_cobranca = models.CharField(
        max_length=20,
        choices=MetodoCobranca.choices,
        default=MetodoCobranca.BOLETO,
        verbose_name='Método de Cobrança',
        help_text='Forma de cobrança deste contrato (habilitada na imobiliária).'
    )

    # Configurações de Multa (personalizadas)
    tipo_valor_multa = models.CharField(
        max_length=10,
        choices=[('PERCENTUAL', 'Percentual'), ('VALOR', 'Valor Fixo')],
        default='PERCENTUAL',
        verbose_name='Tipo de Multa'
    )
    valor_multa_boleto = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Multa do Boleto',
        help_text='Valor em percentual ou reais conforme tipo'
    )

    # Configurações de Juros (personalizadas)
    tipo_valor_juros = models.CharField(
        max_length=10,
        choices=[('PERCENTUAL', 'Percentual'), ('VALOR', 'Valor Fixo')],
        default='PERCENTUAL',
        verbose_name='Tipo de Juros'
    )
    valor_juros_boleto = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=0,
        verbose_name='Juros ao Dia do Boleto',
        help_text='Valor em percentual (0,0333 = 1% ao mês) ou reais'
    )

    # Dias sem encargos
    dias_carencia_boleto = models.IntegerField(
        default=0,
        verbose_name='Dias sem Encargos',
        help_text='Dias sem cobrar multa/juros após vencimento'
    )

    # Desconto
    tipo_valor_desconto = models.CharField(
        max_length=10,
        choices=[('PERCENTUAL', 'Percentual'), ('VALOR', 'Valor Fixo')],
        default='PERCENTUAL',
        verbose_name='Tipo de Desconto'
    )
    valor_desconto_boleto = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Desconto do Boleto',
        help_text='Valor em percentual ou reais conforme tipo'
    )
    dias_desconto_boleto = models.IntegerField(
        default=0,
        verbose_name='Dias para Desconto',
        help_text='Dias antes do vencimento para conceder desconto'
    )

    # Instruções personalizadas
    instrucao_boleto_1 = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Instrução 1',
        help_text='Primeira linha de instrução do boleto'
    )
    instrucao_boleto_2 = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Instrução 2',
        help_text='Segunda linha de instrução do boleto'
    )
    instrucao_boleto_3 = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Instrução 3',
        help_text='Terceira linha de instrução do boleto'
    )

    # Observações
    observacoes = models.TextField(
        blank=True,
        verbose_name='Observações',
        help_text='Observações gerais sobre o contrato'
    )

    # Campos calculados
    valor_financiado = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        editable=False,
        verbose_name='Valor Financiado',
        help_text='Valor Total - Valor de Entrada'
    )
    valor_parcela_original = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        editable=False,
        verbose_name='Valor Original da Parcela',
        help_text='Valor inicial de cada parcela (sem reajustes)'
    )

    class Meta:
        verbose_name = 'Contrato'
        verbose_name_plural = 'Contratos'
        ordering = ['-data_contrato', 'numero_contrato']
        indexes = [
            models.Index(fields=['numero_contrato']),
            models.Index(fields=['status']),
            models.Index(fields=['data_contrato']),
        ]
        constraints = [
            # Um imóvel não pode ter dois contratos em vigor ao mesmo tempo.
            # Contratos QUITADO/CANCELADO ficam de fora: o mesmo imóvel pode ser
            # revendido depois de quitado ou de um distrato.
            models.UniqueConstraint(
                fields=['imovel'],
                condition=models.Q(status__in=['ATIVO', 'SUSPENSO']),
                name='unique_contrato_vigente_por_imovel',
            ),
        ]

    def __str__(self):
        return f"Contrato {self.numero_contrato} - {self.comprador.nome}"

    @property
    def esta_totalmente_pago(self) -> bool:
        """
        True quando todas as parcelas do contrato estão pagas.

        Base para o status QUITADO e para excluir o contrato da régua de
        reajuste: sem saldo devedor não há valor a corrigir.
        """
        parcelas = self.parcelas.all()
        total = len(parcelas) if hasattr(parcelas, '__len__') else parcelas.count()
        if not total:
            return False
        return not any(not p.pago for p in parcelas)

    @staticmethod
    def _pct_ou_padrao(valor, padrao):
        """Percentual configurado; só cai no padrão quando NÃO informado (0% é válido)."""
        return Decimal(padrao) if valor is None else valor

    def sincronizar_quitacao(self, salvar=True) -> bool:
        """
        Promove o contrato a QUITADO quando todas as parcelas estão pagas.

        Só age sobre contratos em vigor (ATIVO/SUSPENSO) — CANCELADO é decisão
        comercial e não deve ser sobrescrito. Retorna True se mudou o status.
        """
        if self.status not in (StatusContrato.ATIVO, StatusContrato.SUSPENSO):
            return False
        if not self.esta_totalmente_pago:
            return False
        self.status = StatusContrato.QUITADO
        if salvar:
            self.save(update_fields=['status'])
        return True

    def get_config_boleto(self):
        """
        Retorna as configurações de boleto do contrato.
        Se usar_config_boleto_imobiliaria=True, retorna valores da imobiliária.
        Caso contrário, retorna valores personalizados do contrato.

        Returns:
            dict: Configurações de boleto
        """
        if self.usar_config_boleto_imobiliaria:
            imob = self.imobiliaria
            return {
                'tipo_valor_multa': imob.tipo_valor_multa,
                'valor_multa': imob.percentual_multa_padrao,
                'tipo_valor_juros': imob.tipo_valor_juros,
                'valor_juros': imob.percentual_juros_padrao,
                'dias_carencia': imob.dias_para_encargos_padrao,
                'tipo_valor_desconto': imob.tipo_valor_desconto,
                'valor_desconto': imob.percentual_desconto_padrao,
                'dias_desconto': imob.dias_para_desconto_padrao,
                'instrucao_1': imob.instrucao_padrao,
                'instrucao_2': '',
                'instrucao_3': '',
                'tipo_titulo': imob.tipo_titulo,
                'aceite': imob.aceite,
            }
        else:
            return {
                'tipo_valor_multa': self.tipo_valor_multa,
                'valor_multa': self.valor_multa_boleto,
                'tipo_valor_juros': self.tipo_valor_juros,
                'valor_juros': self.valor_juros_boleto,
                'dias_carencia': self.dias_carencia_boleto,
                'tipo_valor_desconto': self.tipo_valor_desconto,
                'valor_desconto': self.valor_desconto_boleto,
                'dias_desconto': self.dias_desconto_boleto,
                'instrucao_1': self.instrucao_boleto_1,
                'instrucao_2': self.instrucao_boleto_2,
                'instrucao_3': self.instrucao_boleto_3,
                'tipo_titulo': self.imobiliaria.tipo_titulo,
                'aceite': self.imobiliaria.aceite,
            }

    def get_conta_bancaria(self):
        """
        Retorna a conta bancária para geração de boletos.
        Prioridade: 1) Conta do contrato, 2) Conta principal da imobiliária
        """
        if self.conta_bancaria_padrao:
            return self.conta_bancaria_padrao
        return self.imobiliaria.contas_bancarias.filter(
            principal=True, ativo=True
        ).first()

    # ── Pix Automático (débito recorrente) — Fase 8 ──
    def aderir_pix_automatico(self):
        """
        Cria a recorrência de Pix Automático no gateway e registra localmente
        (RecorrenciaPix, status CRIADA). Exige conta C6/Sicoob.
        """
        from financeiro.models import RecorrenciaPix, RecStatusPA
        from financeiro.services.boleto_api_client import BoletoApiClient
        conta = self.get_conta_bancaria()
        if not conta or (conta.provider or 'pycobranca') == 'pycobranca':
            return {'sucesso': False, 'erro': 'Pix Automático exige conta C6/Sicoob.'}
        rec = getattr(self, 'recorrencia_pix', None)
        if rec and rec.status in (RecStatusPA.CRIADA, RecStatusPA.APROVADA):
            return {'sucesso': False, 'erro': 'Contrato já tem recorrência ativa.'}
        doc = getattr(self.comprador, 'cnpj', '') or getattr(self.comprador, 'cpf', '')
        dados = {
            'devedor': {'nome': self.comprador.nome, 'documento': doc},
            'valor': float(self.valor_parcela_original or 0),
            'periodicidade': 'MENSAL',
            'contrato': self.numero_contrato,
        }
        r = BoletoApiClient().criar_recorrencia(
            conta.tenant_id, conta.provider, dados,
            bapi_token=(getattr(conta, 'bapi_token', '') or None))
        if not r.get('sucesso'):
            return r
        RecorrenciaPix.objects.update_or_create(
            contrato=self,
            defaults={'id_rec': r['id_rec'], 'provider': conta.provider,
                      'status': RecStatusPA.CRIADA, 'aprovada_em': None, 'cancelada_em': None},
        )
        return {'sucesso': True, 'id_rec': r['id_rec']}

    def cancelar_pix_automatico(self):
        """Cancela a recorrência no gateway (PATCH) e marca CANCELADA localmente."""
        from financeiro.models import RecStatusPA
        from financeiro.services.boleto_api_client import BoletoApiClient
        rec = getattr(self, 'recorrencia_pix', None)
        if not rec or not rec.id_rec:
            return {'sucesso': False, 'erro': 'Sem recorrência para cancelar.'}
        conta = self.get_conta_bancaria()
        r = BoletoApiClient().cancelar_recorrencia(
            rec.id_rec, getattr(conta, 'tenant_id', '') or '', rec.provider,
            bapi_token=(getattr(conta, 'bapi_token', '') or None))
        if r.get('sucesso'):
            rec.transicionar(RecStatusPA.CANCELADA)
        return r

    def clean(self):
        """Validações de negócio do contrato"""
        super().clean()
        errors = {}

        # Um imóvel só pode ter um contrato em vigor. A constraint no banco
        # garante a integridade; aqui a mensagem chega amigável ao usuário.
        if self.imovel_id and self.status in ('ATIVO', 'SUSPENSO'):
            outro = Contrato.objects.filter(
                imovel_id=self.imovel_id, status__in=['ATIVO', 'SUSPENSO'],
            ).exclude(pk=self.pk).first()
            if outro:
                errors['imovel'] = (
                    f'Este imóvel já possui o contrato {outro.numero_contrato} '
                    f'em vigor ({outro.get_status_display()}). Quite ou cancele '
                    f'o contrato anterior antes de vender o imóvel novamente.'
                )

        # Validar prazo máximo de 360 meses
        if self.numero_parcelas is not None and self.numero_parcelas > 360:
            errors['numero_parcelas'] = 'O número máximo de parcelas é 360 (30 anos).'

        if self.numero_parcelas is not None and self.numero_parcelas < 1:
            errors['numero_parcelas'] = 'O contrato deve ter pelo menos 1 parcela.'

        # Validar máximo de 30 prestações intermediárias
        if self.quantidade_intermediarias and self.quantidade_intermediarias > 30:
            errors['quantidade_intermediarias'] = 'O máximo de prestações intermediárias é 30.'

        # Validar prazo de reajuste (padrão 12, mínimo 1, máximo 24)
        if self.prazo_reajuste_meses is not None:
            if self.prazo_reajuste_meses < 1:
                errors['prazo_reajuste_meses'] = 'O prazo mínimo de reajuste é 1 mês.'
            elif self.prazo_reajuste_meses > 24:
                errors['prazo_reajuste_meses'] = 'O prazo máximo de reajuste é 24 meses.'

        # Validar valor de entrada não pode exceder valor total
        if self.valor_entrada and self.valor_total:
            if self.valor_entrada >= self.valor_total:
                errors['valor_entrada'] = 'O valor de entrada deve ser menor que o valor total do contrato.'

        # Validar dia de vencimento (1-28 recomendado para evitar problemas com meses curtos)
        # Item 2.2: Alerta sobre dias > 28 que podem causar ajustes em meses curtos
        if self.dia_vencimento and self.dia_vencimento > 28:
            from contratos.validators import validar_dia_vencimento
            valido, aviso = validar_dia_vencimento(self.dia_vencimento)
            # Registra aviso em campo de observacoes se existir
            if aviso and not errors:
                import logging
                logging.getLogger(__name__).warning(
                    f'Contrato {self.numero_contrato}: {aviso}'
                )

        # Validar que a data do primeiro vencimento não é anterior à data do contrato
        if self.data_primeiro_vencimento and self.data_contrato:
            if self.data_primeiro_vencimento < self.data_contrato:
                errors['data_primeiro_vencimento'] = 'A data do primeiro vencimento não pode ser anterior à data do contrato.'

        # Validar juros e multa dentro de limites legais
        if self.percentual_juros_mora and self.percentual_juros_mora > Decimal('2.00'):
            errors['percentual_juros_mora'] = 'O limite legal de juros de mora é 2% ao mês.'

        if self.percentual_multa and self.percentual_multa > Decimal('2.00'):
            errors['percentual_multa'] = 'O limite legal de multa é 2%.'

        # Validar que imóvel pertence à mesma imobiliária do contrato
        if self.imovel_id and self.imobiliaria_id:
            if hasattr(self, 'imovel') and self.imovel.imobiliaria_id != self.imobiliaria_id:
                errors['imovel'] = 'O imóvel deve pertencer à mesma imobiliária do contrato.'
        # NOTA: Comprador NÃO tem campo imobiliaria - um comprador pode
        # comprar imóveis de diferentes imobiliárias através de diferentes contratos

        # Método de cobrança deve estar habilitado na imobiliária.
        # Lenient: só valida quando a imobiliária tem métodos definidos.
        if self.imobiliaria_id and self.metodo_cobranca:
            metodos = self.imobiliaria.metodos_oferecidos()
            if metodos and self.metodo_cobranca not in metodos:
                errors['metodo_cobranca'] = (
                    f'O método de cobrança "{self.get_metodo_cobranca_display()}" '
                    f'não está habilitado na imobiliária.'
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Override do save para calcular campos automáticos"""
        # Executar validações de negócio
        self.full_clean()

        # Calcular valor financiado (quantizado para 2 casas decimais)
        self.valor_financiado = (self.valor_total - self.valor_entrada).quantize(Decimal('0.01'))

        # Calcular valor da parcela original (quantizado para 2 casas decimais)
        if self.numero_parcelas > 0:
            self.valor_parcela_original = (self.valor_financiado / self.numero_parcelas).quantize(Decimal('0.01'))

        super().save(*args, **kwargs)

        # Gerar parcelas se ainda não foram geradas
        if not self.parcelas.exists():
            self.gerar_parcelas()

    @transaction.atomic
    def gerar_parcelas(self, ate_mes_atual=False):
        """
        Gera as parcelas do contrato

        Args:
            ate_mes_atual: Se True, gera parcelas apenas até o mês atual (útil para dados de teste)
        """
        from financeiro.models import Parcela
        from django.utils import timezone

        data_vencimento = self.data_primeiro_vencimento
        valor_parcela = self.valor_parcela_original
        parcelas_criadas = []

        # Data limite: último dia do mês atual
        if ate_mes_atual:
            hoje = timezone.now().date()
            data_limite = hoje.replace(day=1) + relativedelta(months=1) - relativedelta(days=1)
        else:
            data_limite = None

        prazo_ciclo = self.prazo_reajuste_meses or 12

        from contratos.utils import ajustar_data_vencimento

        for numero in range(1, self.numero_parcelas + 1):
            # Se ate_mes_atual=True, parar quando vencimento ultrapassar o mês atual
            if data_limite and data_vencimento > data_limite:
                break

            # Ciclo de reajuste da parcela: 1 para as primeiras prazo_ciclo parcelas,
            # 2 para as próximas, etc. Usado na trava de boleto e na grid de reajustes.
            ciclo_reajuste = (numero - 1) // prazo_ciclo + 1

            parcelas_criadas.append(Parcela(
                contrato=self,
                numero_parcela=numero,
                data_vencimento=data_vencimento,
                valor_original=valor_parcela,
                valor_atual=valor_parcela,
                ciclo_reajuste=ciclo_reajuste,
            ))

            # Avançar para o próximo mês, mantendo o dia de vencimento
            # Item 2.3: Usar ajuste inteligente que considera meses curtos e feriados
            proximo_mes = data_vencimento + relativedelta(months=1)
            data_vencimento, motivo_ajuste = ajustar_data_vencimento(
                dia_desejado=self.dia_vencimento,
                mes=proximo_mes.month,
                ano=proximo_mes.year,
                ajustar_feriado=True,
                ajustar_fim_semana=False  # Boletos podem vencer em fins de semana
            )

        # bulk_create: contratos de 360 meses geravam 360 INSERTs individuais —
        # em banco remoto (Supabase) isso domina o tempo de criação do contrato
        Parcela.objects.bulk_create(parcelas_criadas, batch_size=500)

        return parcelas_criadas

    @transaction.atomic
    def completar_parcelas_faltantes(self):
        """
        Cria somente as parcelas que ainda não existem no contrato.
        Útil quando gerar_parcelas() foi chamado com ate_mes_atual=True e agora
        as parcelas futuras precisam ser criadas.

        Returns:
            list[int]: Números das parcelas criadas
        """
        from financeiro.models import Parcela
        from contratos.utils import ajustar_data_vencimento

        existentes = set(self.parcelas.values_list('numero_parcela', flat=True))
        if len(existentes) >= self.numero_parcelas:
            return []

        prazo_ciclo = self.prazo_reajuste_meses or 12
        data_vencimento = self.data_primeiro_vencimento
        criados = []

        for numero in range(1, self.numero_parcelas + 1):
            ciclo_reajuste = (numero - 1) // prazo_ciclo + 1

            if numero not in existentes:
                Parcela.objects.create(
                    contrato=self,
                    numero_parcela=numero,
                    data_vencimento=data_vencimento,
                    valor_original=self.valor_parcela_original,
                    valor_atual=self.valor_parcela_original,
                    ciclo_reajuste=ciclo_reajuste,
                )
                criados.append(numero)

            proximo_mes = data_vencimento + relativedelta(months=1)
            data_vencimento, _ = ajustar_data_vencimento(
                dia_desejado=self.dia_vencimento,
                mes=proximo_mes.month,
                ano=proximo_mes.year,
                ajustar_feriado=True,
                ajustar_fim_semana=False,
            )

        return criados

    # Situações da parcela no recálculo da amortização (HU-14 / D15)
    RECALC_PAGA = 'PAGA'
    RECALC_PARCIAL = 'PARCIALMENTE_PAGA'
    RECALC_REAJUSTADA = 'REAJUSTADA'
    RECALC_ABERTA = 'EM_ABERTO'
    RECALC_SITUACOES = {
        RECALC_PAGA: 'Paga — preservada',
        RECALC_PARCIAL: 'Parcialmente paga — preservada',
        RECALC_REAJUSTADA: 'Reajustada — recalculada mantendo os ciclos aplicados',
        RECALC_ABERTA: 'Em aberto — recalculada conforme o contrato',
    }

    @staticmethod
    def _parcela_tem_cobranca_ativa(parcela):
        """
        True quando a parcela tem boleto/cobrança emitido e ainda vivo no banco
        (registrado, gerado, vencido ou protestado; ou cobrança da Boleto-API
        pendente/registrada). Boleto cancelado, baixado ou pago não conta.
        """
        from financeiro.models import StatusBoleto, StatusCobranca
        if parcela.nosso_numero and parcela.status_boleto in (
            StatusBoleto.GERADO, StatusBoleto.REGISTRADO,
            StatusBoleto.VENCIDO, StatusBoleto.PROTESTADO,
        ):
            return True
        return bool(parcela.cobranca_id) and parcela.status_cobranca in (
            StatusCobranca.PENDENTE, StatusCobranca.REGISTRADA,
            StatusCobranca.AGUARDANDO_CIP,
        )

    def _plano_recalculo_amortizacao(self, base_pv=None):
        """
        Calcula, sem gravar, o resultado do recálculo da amortização das
        parcelas NORMAL (HU-14 / D15). Retorna None quando não há o que
        recalcular.

        Regras por situação da parcela:
        - paga: preservada integralmente;
        - parcialmente paga (pago=False com valor_pago > 0): preservada — o
          sistema ainda não tem pagamento parcial (HU-29), a regra é defensiva;
        - em aberto sem reajuste: recebe o valor da nova tabela (Price/SAC/linear
          com a taxa do ciclo 1), valor_original = valor_atual;
        - reajustada e em aberto: valor_original recebe o valor da nova tabela
          (base sem reajuste) e valor_atual = novo valor_original × fator
          acumulado dos ciclos já aplicados (valor_atual / valor_original
          antes do recálculo). Nenhum índice é aplicado de novo e nenhum
          Reajuste é criado — recalcular duas vezes dá o mesmo resultado;
        - com boleto/cobrança ativo: recalculada, mas marcada como
          `precisa_atualizacao_bancaria` quando o valor muda. Nada é cancelado
          nem reemitido no banco.
        Parcela "cancelada" não existe no modelo (StatusBoleto.CANCELADO é do
        boleto, não da parcela, e a parcela segue devida).
        """
        from financeiro.models import TipoParcela

        pv = base_pv if base_pv is not None else self.valor_financiado
        if pv <= 0 or self.numero_parcelas <= 0:
            return None

        taxa = TabelaJurosContrato.get_juros_para_ciclo(self, 1) or Decimal('0')
        sac = self.tipo_amortizacao == TipoAmortizacao.SAC
        tem_reajuste_aplicado = self.reajustes.filter(aplicado=True).exists()

        normais = list(
            self.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by('numero_parcela')
        )

        def _fator(p):
            if (not tem_reajuste_aplicado or not p.valor_original
                    or p.valor_atual == p.valor_original):
                return Decimal('1')
            return p.valor_atual / p.valor_original

        def _amortizacao_base(p):
            # Amortização do principal em termos do contrato (sem reajuste).
            # No SAC o reajuste corrige a amortização junto com a prestação;
            # na Price/linear ela fica na base.
            amort = p.amortizacao if p.amortizacao is not None else p.valor_original
            fator = _fator(p)
            if sac and fator != 1:
                amort = (amort / fator).quantize(Decimal('0.01'))
            return amort

        itens = []
        preservadas = []
        recalcular = []
        for p in normais:
            if p.pago:
                situacao = self.RECALC_PAGA
            elif p.valor_pago and p.valor_pago > 0:
                situacao = self.RECALC_PARCIAL
            elif _fator(p) != 1:
                situacao = self.RECALC_REAJUSTADA
            else:
                situacao = self.RECALC_ABERTA
            item = {'parcela': p, 'situacao': situacao}
            itens.append(item)
            (preservadas if situacao in (self.RECALC_PAGA, self.RECALC_PARCIAL)
             else recalcular).append(item)

        if not recalcular:
            return None

        # O recálculo distribui só o saldo ainda não amortizado
        # (base − amortização das parcelas preservadas) pelas parcelas em aberto.
        if preservadas:
            amortizado = sum(_amortizacao_base(i['parcela']) for i in preservadas)
            pv = max(pv - amortizado, Decimal('0.01'))

        n = len(recalcular)
        if sac:
            # SAC: amortização constante = PV / n; juros_k = saldo_k × taxa/100
            tabela = self._tabela_amortizacao_sac(pv, taxa, n)
        else:
            # Tabela Price: PMT constante = PV × i / (1-(1+i)^-n); taxa 0 = linear
            tabela = self._tabela_amortizacao_price(pv, taxa, n)

        for item, (pmt_k, amort_k, juros_k) in zip(recalcular, tabela):
            p = item['parcela']
            fator = _fator(p)
            if fator == 1:
                novo_atual = pmt_k
            else:
                novo_atual = (pmt_k * fator).quantize(Decimal('0.01'))
                if sac:
                    amort_k = (amort_k * fator).quantize(Decimal('0.01'))
                    juros_k = (juros_k * fator).quantize(Decimal('0.01'))
            item.update({
                'fator': fator,
                'novo_valor_original': pmt_k,
                'novo_valor_atual': novo_atual,
                'nova_amortizacao': amort_k,
                'novo_juros_embutido': juros_k,
            })

        for item in itens:
            p = item['parcela']
            item.setdefault('fator', _fator(p))
            item.setdefault('novo_valor_original', p.valor_original)
            item.setdefault('novo_valor_atual', p.valor_atual)
            item['altera'] = (
                item['novo_valor_atual'] != p.valor_atual
                or item['novo_valor_original'] != p.valor_original
            )
            item['precisa_atualizacao_bancaria'] = (
                item['situacao'] in (self.RECALC_REAJUSTADA, self.RECALC_ABERTA)
                and item['novo_valor_atual'] != p.valor_atual
                and self._parcela_tem_cobranca_ativa(p)
            )

        return {'itens': itens, 'base_pv': pv, 'taxa': taxa, 'tem_preservadas': bool(preservadas)}

    @staticmethod
    def _tabela_amortizacao_price(pv, taxa, n):
        from financeiro.models import Reajuste
        return Reajuste._calcular_price_tabela(pv, taxa, n)

    @staticmethod
    def _tabela_amortizacao_sac(pv, taxa, n):
        from financeiro.models import Reajuste
        return Reajuste._calcular_sac_tabela(pv, taxa, n)

    @staticmethod
    def _resumo_recalculo(plano):
        """Resumo serializável (JSON) de um plano de recálculo."""
        if not plano:
            return {
                'parcelas': [], 'qtd_alteradas': 0,
                'qtd_atualizacao_bancaria': 0, 'parcelas_atualizacao_bancaria': [],
            }
        parcelas = []
        for item in plano['itens']:
            p = item['parcela']
            parcelas.append({
                'numero_parcela': p.numero_parcela,
                'data_vencimento': p.data_vencimento.isoformat() if p.data_vencimento else None,
                'ciclo_reajuste': p.ciclo_reajuste,
                'situacao': item['situacao'],
                'situacao_display': Contrato.RECALC_SITUACOES[item['situacao']],
                'valor_atual': str(p.valor_atual),
                'valor_novo': str(item['novo_valor_atual']),
                'valor_original_novo': str(item['novo_valor_original']),
                'fator_reajuste': str(Decimal(item['fator']).quantize(Decimal('0.000001'))),
                'altera': item['altera'],
                'precisa_atualizacao_bancaria': item['precisa_atualizacao_bancaria'],
                'nosso_numero': p.nosso_numero or '',
            })
        bancarias = [x['numero_parcela'] for x in parcelas if x['precisa_atualizacao_bancaria']]
        return {
            'parcelas': parcelas,
            'qtd_alteradas': sum(1 for x in parcelas if x['altera']),
            'qtd_atualizacao_bancaria': len(bancarias),
            'parcelas_atualizacao_bancaria': bancarias,
        }

    def previa_recalculo_amortizacao(self, base_pv=None):
        """
        Prévia do recálculo (HU-14 / D15): o que `recalcular_amortizacao`
        faria, sem gravar nada. Por parcela: valor atual → novo, ciclo,
        situação e se o boleto já emitido precisa de atualização no banco.
        """
        return self._resumo_recalculo(self._plano_recalculo_amortizacao(base_pv))

    @transaction.atomic
    def recalcular_amortizacao(self, base_pv=None):
        """
        Recalcula valor_original, valor_atual, amortizacao e juros_embutido das
        parcelas NORMAL em aberto, de acordo com tipo_amortizacao e a
        TabelaJurosContrato do ciclo 1, preservando parcelas pagas e os
        reajustes já aplicados (ver `_plano_recalculo_amortizacao`).

        Chamado pelo wizard após criar TabelaJurosContrato, ao criar/editar/
        excluir intermediária com intermediarias_reduzem_pmt, ou pelo admin.
        Não cria Reajuste, não altera o histórico de reajustes e não mexe em
        boleto (status, valor_boleto) — as parcelas com boleto ativo cujo valor
        mudou voltam em `parcelas_atualizacao_bancaria` para atualização manual.

        Args:
            base_pv: Valor presente base. Se None, usa valor_financiado.

        Returns:
            dict: resumo no mesmo formato de `previa_recalculo_amortizacao`.
        """
        from financeiro.models import Parcela as ParcelaModel

        plano = self._plano_recalculo_amortizacao(base_pv)
        resumo = self._resumo_recalculo(plano)
        if not plano:
            return resumo

        recalculadas = [
            i for i in plano['itens']
            if i['situacao'] in (self.RECALC_REAJUSTADA, self.RECALC_ABERTA)
        ]
        updates = []
        for item in recalculadas:
            p = item['parcela']
            p.valor_original = item['novo_valor_original']
            p.valor_atual = item['novo_valor_atual']
            p.amortizacao = item['nova_amortizacao']
            p.juros_embutido = item['novo_juros_embutido']
            updates.append(p)

        ParcelaModel.objects.bulk_update(
            updates, ['valor_original', 'valor_atual', 'amortizacao', 'juros_embutido']
        )

        if resumo['parcelas_atualizacao_bancaria']:
            logger.info(
                'Recálculo da amortização do contrato %s alterou parcelas com boleto '
                'ativo (atualização bancária pendente): %s',
                self.pk, resumo['parcelas_atualizacao_bancaria'],
            )

        # Atualizar valor_parcela_original no contrato só quando nenhuma
        # parcela foi preservada (com parcela paga, o PMT original é histórico).
        if recalculadas and not plano['tem_preservadas']:
            self.valor_parcela_original = recalculadas[0]['novo_valor_original']
            type(self).objects.filter(pk=self.pk).update(
                valor_parcela_original=self.valor_parcela_original
            )

        return resumo

    def gerar_boletos_parcelas(self, parcelas=None, conta_bancaria=None):
        """
        Gera boletos para as parcelas do contrato.

        Args:
            parcelas: Lista de parcelas (opcional, usa todas não pagas se não informado)
            conta_bancaria: Conta bancária para geração (opcional)

        Returns:
            list: Resultados da geração de boletos
        """
        if parcelas is None:
            parcelas = self.parcelas.filter(pago=False)

        # Obter conta bancária se não informada
        if not conta_bancaria:
            imobiliaria = self.imovel.imobiliaria
            conta_bancaria = imobiliaria.contas_bancarias.filter(
                principal=True, ativo=True
            ).first()

        if not conta_bancaria:
            return {'erro': 'Nenhuma conta bancária disponível'}

        resultados = []
        for parcela in parcelas:
            try:
                resultado = parcela.gerar_boleto(conta_bancaria)
                resultados.append({
                    'parcela': parcela.numero_parcela,
                    'sucesso': resultado.get('sucesso', False) if resultado else False,
                    'nosso_numero': resultado.get('nosso_numero', '') if resultado else '',
                })
            except Exception as e:
                logger.exception("Erro ao gerar boleto parcela %s: %s", parcela.numero_parcela, e)
                resultados.append({
                    'parcela': parcela.numero_parcela,
                    'sucesso': False,
                    'erro': str(e),
                })

        return resultados

    def calcular_progresso(self):
        """Calcula o progresso de pagamento do contrato"""
        from django.db.models import Count, Q
        agg = self.parcelas.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
        )
        total = agg['total'] or 0
        if not total:
            return 0
        return (agg['pagas'] / total) * 100

    def calcular_valor_pago(self):
        """Calcula o valor total já pago"""
        from django.db.models import Sum

        valor_pago = self.parcelas.filter(pago=True).aggregate(
            total=Sum('valor_pago')
        )['total'] or Decimal('0.00')

        return valor_pago + self.valor_entrada

    def calcular_saldo_devedor(self):
        """Saldo devedor das parcelas normais em aberto (SAC usa amortizacao; Price usa valor_atual)."""
        from django.db.models import Sum
        from financeiro.models import TipoParcela
        qs = self.parcelas.filter(pago=False, tipo_parcela=TipoParcela.NORMAL)
        agg = qs.aggregate(amort=Sum('amortizacao'), valor=Sum('valor_atual'))
        return saldo_devedor_de_agregado(self.tipo_amortizacao, agg['amort'], agg['valor'])

    def validar_soma_intermediarias(self):
        """
        Valida que a soma das intermediarias nao excede o limite permitido.

        Item 2.1 do Roadmap: Validar que soma das intermediarias nao excede
        valor financiado (limite de 80% para garantir parcelas normais).

        Returns:
            dict: Informacoes sobre a validacao
        """
        from contratos.validators import validar_soma_intermediarias, calcular_percentual_intermediarias

        # Calcular informacoes
        info = calcular_percentual_intermediarias(self)

        # Validar se dentro do limite
        try:
            validar_soma_intermediarias(self)
            info['valido'] = True
            info['erro'] = None
        except ValidationError as e:
            info['valido'] = False
            info['erro'] = str(e.message_dict.get('intermediarias', [str(e)])[0])

        return info

    def verificar_reajuste_necessario(self):
        """Verifica se o contrato precisa de reajuste"""
        if self.tipo_correcao == TipoCorrecao.FIXO:
            return False

        if not self.data_ultimo_reajuste:
            # Se nunca foi reajustado, verificar se já passou o prazo desde a data do contrato
            meses_desde_contrato = (timezone.now().date().year - self.data_contrato.year) * 12 + \
                                  (timezone.now().date().month - self.data_contrato.month)
            return meses_desde_contrato >= self.prazo_reajuste_meses

        # Verificar se passou o prazo desde o último reajuste
        meses_desde_reajuste = (timezone.now().date().year - self.data_ultimo_reajuste.year) * 12 + \
            (timezone.now().date().month - self.data_ultimo_reajuste.month)
        return meses_desde_reajuste >= self.prazo_reajuste_meses

    @property
    def data_proximo_reajuste(self):
        """
        Calcula a data do proximo reajuste.
        Retorna None se:
          - tipo_correcao é FIXO (sem reajuste), ou
          - numero_parcelas <= prazo_reajuste_meses (todas as parcelas estão no
            ciclo 1 — não existe ciclo 2 a reajustar).
        """
        if self.tipo_correcao == TipoCorrecao.FIXO:
            return None

        prazo = self.prazo_reajuste_meses or 12
        # Contrato sem parcelas no ciclo 2 — reajuste não se aplica
        if (self.numero_parcelas or 0) <= prazo:
            return None

        # Data base para calculo
        if self.data_ultimo_reajuste:
            data_base = self.data_ultimo_reajuste
        else:
            data_base = self.data_contrato

        # Adicionar o prazo de reajuste
        return data_base + relativedelta(months=prazo)

    def calcular_ciclo_parcela(self, numero_parcela):
        """
        Calcula o ciclo de reajuste de uma parcela.
        Ciclo 1 = meses 1-12, Ciclo 2 = meses 13-24, etc.

        Args:
            numero_parcela: Número da parcela (1-based)

        Returns:
            int: Número do ciclo (1, 2, 3, ...)
        """
        return ((numero_parcela - 1) // self.prazo_reajuste_meses) + 1

    def get_primeiro_ciclo_bloqueado(self):
        """
        Retorna o número do primeiro ciclo cujo reajuste já venceu mas não foi aplicado.

        Returns:
            int | None: número do ciclo bloqueado, ou None se não há bloqueio.
        """
        if self.tipo_correcao == TipoCorrecao.FIXO:
            return None

        prazo = self.prazo_reajuste_meses or 12
        from django.utils import timezone as tz

        hoje = tz.now().date()
        total_ciclos = (self.numero_parcelas - 1) // prazo + 1

        for ciclo in range(2, total_ciclos + 1):
            data_reajuste = self.data_contrato + relativedelta(months=(ciclo - 1) * prazo)
            if hoje < data_reajuste:
                break  # ciclos futuros não bloqueiam
            from financeiro.models import Reajuste
            if not Reajuste.objects.filter(contrato=self, ciclo=ciclo, aplicado=True).exists():
                return ciclo

        return None

    def pode_gerar_boleto(self, numero_parcela, ciclos_aplicados=None):
        """
        Verifica se é possível gerar boleto para uma parcela específica.

        Regra de cascata: se QUALQUER ciclo entre 2 e o ciclo da parcela já
        venceu (hoje >= data_prevista) e ainda não foi aplicado, a parcela e
        todas as subsequentes ficam bloqueadas.

        Índice FIXO nunca bloqueia.

        Args:
            numero_parcela: Número da parcela a verificar
            ciclos_aplicados: (opcional) conjunto de ciclos já reajustados
                (aplicado=True) deste contrato. Quando fornecido, evita uma
                consulta a Reajuste por ciclo — usado em telas/lotes que
                pré-carregam os ciclos de vários contratos de uma vez. Quando
                None (padrão), consulta o banco (comportamento original).

        Returns:
            tuple: (pode_gerar: bool, motivo: str)
        """
        if self.tipo_correcao == TipoCorrecao.FIXO:
            return True, "Índice FIXO — sem necessidade de reajuste."

        prazo = self.prazo_reajuste_meses or 12
        ciclo_parcela = (numero_parcela - 1) // prazo + 1

        if ciclo_parcela <= 1:
            return True, "Primeiro ciclo — liberado."

        bloqueio = self.ciclo_reajuste_bloqueante(numero_parcela, ciclos_aplicados)
        if bloqueio:
            ciclo_check, data_reajuste = bloqueio
            return False, (
                f"Reajuste do ciclo {ciclo_check} pendente desde "
                f"{data_reajuste.strftime('%d/%m/%Y')}. "
                f"Execute o reajuste antes de gerar boletos."
            )

        return True, f"Reajuste do ciclo {ciclo_parcela} aplicado."

    def ciclo_reajuste_bloqueante(self, numero_parcela, ciclos_aplicados=None):
        """
        HU-06: ciclo que bloqueia o boleto da parcela, pela mesma cascata de
        `pode_gerar_boleto`. Retorna `(ciclo, data_prevista)` do primeiro ciclo
        vencido e não aplicado entre 2 e o ciclo da parcela, ou None.
        """
        if self.tipo_correcao == TipoCorrecao.FIXO:
            return None

        prazo = self.prazo_reajuste_meses or 12
        ciclo_parcela = (numero_parcela - 1) // prazo + 1
        if ciclo_parcela <= 1:
            return None

        from django.utils import timezone as tz

        hoje = tz.now().date()

        # Verifica em cascata do ciclo 2 até o ciclo desta parcela
        for ciclo_check in range(2, ciclo_parcela + 1):
            data_reajuste = self.data_contrato + relativedelta(months=(ciclo_check - 1) * prazo)
            if hoje < data_reajuste:
                break  # ciclo ainda não venceu

            if ciclos_aplicados is not None:
                reajuste_aplicado = ciclo_check in ciclos_aplicados
            else:
                from financeiro.models import Reajuste
                reajuste_aplicado = Reajuste.objects.filter(
                    contrato=self, ciclo=ciclo_check, aplicado=True
                ).exists()
            if not reajuste_aplicado:
                return ciclo_check, data_reajuste

        return None

    def verificar_bloqueio_reajuste(self):
        """
        Verifica e atualiza o status de bloqueio de boleto por reajuste.

        Returns:
            bool: True se está bloqueado, False se liberado
        """
        if self.tipo_correcao == TipoCorrecao.FIXO:
            self.bloqueio_boleto_reajuste = False
            return False

        # Verificar se a próxima parcela a gerar boleto está em um novo ciclo
        proxima_parcela = self.ultimo_mes_boleto_gerado + 1
        if proxima_parcela > self.numero_parcelas:
            self.bloqueio_boleto_reajuste = False
            return False

        ciclo_proxima = self.calcular_ciclo_parcela(proxima_parcela)

        # Se está no primeiro ciclo, não há bloqueio
        if ciclo_proxima == 1:
            self.bloqueio_boleto_reajuste = False
            return False

        # Verificar se reajuste foi aplicado
        pode_gerar, _ = self.pode_gerar_boleto(proxima_parcela)
        self.bloqueio_boleto_reajuste = not pode_gerar
        self.save(update_fields=['bloqueio_boleto_reajuste'])
        return self.bloqueio_boleto_reajuste

    def get_parcelas_ciclo(self, ciclo):
        """
        Retorna as parcelas de um ciclo específico.

        Args:
            ciclo: Número do ciclo (1, 2, 3, ...)

        Returns:
            QuerySet: Parcelas do ciclo
        """
        inicio = (ciclo - 1) * self.prazo_reajuste_meses + 1
        fim = ciclo * self.prazo_reajuste_meses
        return self.parcelas.filter(
            numero_parcela__gte=inicio,
            numero_parcela__lte=fim
        )

    def get_parcelas_a_pagar(self):
        """
        Retorna as parcelas não pagas do contrato.

        Returns:
            QuerySet: Parcelas não pagas ordenadas por vencimento
        """
        return self.parcelas.filter(pago=False).order_by('data_vencimento')

    def get_parcelas_pagas(self):
        """
        Retorna as parcelas pagas do contrato.

        Returns:
            QuerySet: Parcelas pagas ordenadas por data de pagamento
        """
        return self.parcelas.filter(pago=True).order_by('-data_pagamento')

    def get_parcelas_vencidas(self):
        """
        Retorna as parcelas vencidas e não pagas.

        Returns:
            QuerySet: Parcelas vencidas
        """
        return self.parcelas.filter(
            pago=False,
            data_vencimento__lt=timezone.now().date()
        ).order_by('data_vencimento')

    def get_resumo_financeiro(self):
        """
        Retorna um resumo financeiro do contrato.

        Returns:
            dict: Resumo com totais e estatísticas
        """
        from django.db.models import Sum, Count, Q
        from financeiro.models import TipoParcela

        hoje = timezone.now().date()
        agg = self.parcelas.aggregate(
            total=Count('id'),
            pagas=Count('id', filter=Q(pago=True)),
            a_pagar=Count('id', filter=Q(pago=False)),
            vencidas=Count('id', filter=Q(pago=False, data_vencimento__lt=hoje)),
            total_pago=Sum('valor_pago', filter=Q(pago=True)),
            total_a_pagar=Sum('valor_atual', filter=Q(pago=False)),
            total_vencido=Sum('valor_atual', filter=Q(pago=False, data_vencimento__lt=hoje)),
            total_juros=Sum('valor_juros', filter=Q(pago=False, data_vencimento__lt=hoje)),
            total_multa=Sum('valor_multa', filter=Q(pago=False, data_vencimento__lt=hoje)),
            saldo_normal_valor=Sum('valor_atual', filter=Q(pago=False, tipo_parcela=TipoParcela.NORMAL)),
            saldo_normal_amort=Sum('amortizacao', filter=Q(pago=False, tipo_parcela=TipoParcela.NORMAL)),
        )

        total = agg['total'] or 0
        pagas_qt = agg['pagas'] or 0
        progresso = (pagas_qt / total * 100) if total else 0

        saldo = saldo_devedor_de_agregado(
            self.tipo_amortizacao, agg['saldo_normal_amort'], agg['saldo_normal_valor']
        )

        return {
            'valor_contrato': self.valor_total,
            'valor_entrada': self.valor_entrada,
            'valor_financiado': self.valor_financiado,
            'total_parcelas': total,
            'parcelas_pagas': pagas_qt,
            'parcelas_a_pagar': agg['a_pagar'] or 0,
            'parcelas_vencidas': agg['vencidas'] or 0,
            'total_pago': (agg['total_pago'] or Decimal('0.00')) + self.valor_entrada,
            'total_a_pagar': agg['total_a_pagar'] or Decimal('0.00'),
            'total_vencido': agg['total_vencido'] or Decimal('0.00'),
            'total_juros_acumulado': agg['total_juros'] or Decimal('0.00'),
            'total_multa_acumulada': agg['total_multa'] or Decimal('0.00'),
            'saldo_devedor': saldo,
            'progresso_percentual': progresso,
            'ciclo_atual': self.ciclo_reajuste_atual,
            'bloqueio_reajuste': self.bloqueio_boleto_reajuste,
        }

    def calcular_mora_pro_rata(self, valor_base, data_vencimento, data_calculo=None):
        """
        G-16: Calcula juros de mora pro rata die.

        Fórmula: juro_diario = percentual_juros_mora / 30
        Juros = valor_base × juro_diario × dias_atraso

        Args:
            valor_base (Decimal): valor da parcela em atraso
            data_vencimento (date): data de vencimento da parcela
            data_calculo (date, optional): data de referência (padrão: hoje)

        Returns:
            dict com: dias_atraso, taxa_diaria, valor_juros, valor_multa, total
        """
        from django.utils import timezone as tz
        data_ref = data_calculo or tz.now().date()
        dias_atraso = max(0, (data_ref - data_vencimento).days)

        # Taxa diária = taxa mensal / 30 (pro rata die simples, conforme cláusula contratual)
        taxa_mensal = self._pct_ou_padrao(self.percentual_juros_mora, '1.0000')
        taxa_diaria = taxa_mensal / Decimal('30')

        valor_juros = (valor_base * taxa_diaria * dias_atraso / Decimal('100')).quantize(Decimal('0.01'))
        valor_multa = (valor_base * self._pct_ou_padrao(self.percentual_multa, '2.0000') / Decimal('100')).quantize(Decimal('0.01'))

        return {
            'dias_atraso': dias_atraso,
            'taxa_diaria': taxa_diaria,
            'taxa_mensal': taxa_mensal,
            'valor_base': valor_base,
            'valor_juros': valor_juros,
            'valor_multa': valor_multa,
            'total': valor_base + valor_juros + valor_multa,
        }

    def calcular_rescisao(self, data_rescisao=None):
        """
        G-11: Calcula o valor de devolução em caso de rescisão pelo comprador.

        Fórmula (cláusula contratual Parque das Nogueiras):
          Saldo atualizado = saldo devedor atual
          Fruição        = saldo_atual × percentual_fruicao / 100 × meses_ocupados
          Multa penal    = saldo_atual × percentual_multa_rescisao_penal / 100
          Desp. adm.     = saldo_atual × percentual_multa_rescisao_adm / 100
          Valor pago     = entrada + parcelas pagas (valor pago)
          Devolução      = valor_pago − fruição − multa_penal − desp_adm

        Returns:
            dict com todos os componentes do cálculo
        """
        from django.utils import timezone as tz
        from django.db.models import Sum

        data_ref = data_rescisao or tz.now().date()
        saldo = self.calcular_saldo_devedor()

        # Meses desde o início do contrato (uso do imóvel pelo comprador)
        meses_ocupados = (
            (data_ref.year - self.data_contrato.year) * 12
            + (data_ref.month - self.data_contrato.month)
        )
        meses_ocupados = max(0, meses_ocupados)

        # Valores pagos (entrada + parcelas normais + intermediárias quitadas).
        # HU-11: a parcela vinculada a uma intermediária paga já entra na soma
        # das intermediárias — excluída aqui para não contar o valor duas vezes.
        total_pago_parcelas = self.parcelas.filter(pago=True).exclude(
            intermediaria_origem__paga=True
        ).aggregate(
            total=Sum('valor_pago')
        )['total'] or Decimal('0.00')
        total_pago_intermediarias = self.intermediarias.filter(paga=True).aggregate(
            total=Sum('valor_pago')
        )['total'] or Decimal('0.00')
        total_pago = (self.valor_entrada or Decimal('0.00')) + total_pago_parcelas + total_pago_intermediarias

        # Encargos de rescisão calculados sobre o saldo atualizado
        pct_fruicao = self._pct_ou_padrao(self.percentual_fruicao, '0.5000') / Decimal('100')
        pct_penal = self._pct_ou_padrao(self.percentual_multa_rescisao_penal, '10.0000') / Decimal('100')
        pct_adm = self._pct_ou_padrao(self.percentual_multa_rescisao_adm, '12.0000') / Decimal('100')

        fruicao = (saldo * pct_fruicao * meses_ocupados).quantize(Decimal('0.01'))
        multa_penal = (saldo * pct_penal).quantize(Decimal('0.01'))
        desp_adm = (saldo * pct_adm).quantize(Decimal('0.01'))

        total_retencoes = fruicao + multa_penal + desp_adm
        devolucao = max(Decimal('0.00'), (total_pago - total_retencoes).quantize(Decimal('0.01')))

        # Lei 13.786/2018 art. 67-A §2°: pena convencional ≤ 25% do total pago
        pena_convencional = multa_penal + desp_adm
        retencao_penal_maxima_legal = (total_pago * Decimal('0.25')).quantize(Decimal('0.01'))
        alerta_limite_legal = bool(total_pago > Decimal('0') and pena_convencional > retencao_penal_maxima_legal)
        pena_limitada_legal = min(pena_convencional, retencao_penal_maxima_legal)
        devolucao_legal = max(
            Decimal('0.00'),
            (total_pago - fruicao - pena_limitada_legal).quantize(Decimal('0.01'))
        )

        return {
            'data_rescisao': data_ref,
            'saldo_devedor': saldo,
            'meses_ocupados': meses_ocupados,
            'valor_pago_total': total_pago,
            'valor_entrada': self.valor_entrada or Decimal('0.00'),
            'valor_pago_parcelas': total_pago_parcelas,
            'valor_pago_intermediarias': total_pago_intermediarias,
            'percentual_fruicao': self._pct_ou_padrao(self.percentual_fruicao, '0.5000'),
            'fruicao': fruicao,
            'percentual_multa_penal': self._pct_ou_padrao(self.percentual_multa_rescisao_penal, '10.0000'),
            'multa_penal': multa_penal,
            'percentual_desp_adm': self._pct_ou_padrao(self.percentual_multa_rescisao_adm, '12.0000'),
            'desp_adm': desp_adm,
            'total_retencoes': total_retencoes,
            'devolucao': devolucao,
            'pena_convencional': pena_convencional,
            'retencao_penal_maxima_legal': retencao_penal_maxima_legal,
            'alerta_limite_legal': alerta_limite_legal,
            'devolucao_legal': devolucao_legal,
        }

    def calcular_cessao(self, data_cessao=None):
        """
        G-12: Calcula a taxa de cessão de direitos.

        Fórmula: taxa_cessao = saldo_devedor × percentual_cessao / 100

        Returns:
            dict com os componentes do cálculo de cessão
        """
        from django.utils import timezone as tz

        data_ref = data_cessao or tz.now().date()
        saldo = self.calcular_saldo_devedor()

        pct_cessao = self._pct_ou_padrao(self.percentual_cessao, '3.0000') / Decimal('100')
        taxa = (saldo * pct_cessao).quantize(Decimal('0.01'))

        return {
            'data_cessao': data_ref,
            'saldo_devedor': saldo,
            'percentual_cessao': self._pct_ou_padrao(self.percentual_cessao, '3.0000'),
            'taxa_cessao': taxa,
            'saldo_apos_cessao': saldo,  # saldo permanece — apenas a taxa muda de titular
        }


class TabelaJurosContrato(TimeStampedModel):
    """
    Tabela de juros compostos escalantes por ciclo de reajuste.

    Permite modelar contratos onde a taxa de juros mensais embutida nas parcelas
    varia conforme o ano/ciclo (ex: Ano 1 fixo, Ano 2: 0,60% a.m., Ano 3: 0,65% a.m.).
    Esta estrutura substitui o campo único `spread_reajuste` para contratos com
    juros progressivos definidos em cláusula contratual.

    Exemplo (Minuta Parque das Nogueiras):
        ciclo 1: juros_mensal=0.0000  (parcela fixa no 1º ano)
        ciclo 2: juros_mensal=0.6000
        ciclo 3: juros_mensal=0.6500
        ...
        ciclo 7, ciclo_fim=None: juros_mensal=0.8500  (ciclos 7 em diante)
    """
    contrato = models.ForeignKey(
        'Contrato',
        on_delete=models.CASCADE,
        related_name='tabela_juros',
        verbose_name='Contrato'
    )
    ciclo_inicio = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        verbose_name='Ciclo Início',
        help_text='Primeiro ciclo de reajuste em que esta taxa se aplica (1 = ano 1)'
    )
    ciclo_fim = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        verbose_name='Ciclo Fim',
        help_text='Último ciclo de aplicação. Deixe em branco para "este ciclo em diante"'
    )
    juros_mensal = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        validators=[MinValueValidator(Decimal('0'))],
        verbose_name='Juros Mensais (%)',
        help_text='Taxa de juros compostos mensais embutida nas parcelas deste ciclo (ex: 0.6000 = 0,60% a.m.)'
    )
    observacoes = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Observações',
        help_text='Ex: Conforme cláusula 8.2 do contrato'
    )

    class Meta:
        verbose_name = 'Tabela de Juros por Ciclo'
        verbose_name_plural = 'Tabela de Juros por Ciclo'
        ordering = ['contrato', 'ciclo_inicio']
        indexes = [
            models.Index(fields=['contrato', 'ciclo_inicio']),
        ]

    def __str__(self):
        fim = str(self.ciclo_fim) if self.ciclo_fim else '∞'
        return f"Contrato {self.contrato.numero_contrato} — Ciclos {self.ciclo_inicio}–{fim}: {self.juros_mensal}% a.m."

    def clean(self):
        if self.ciclo_fim is not None and self.ciclo_fim < self.ciclo_inicio:
            raise ValidationError({'ciclo_fim': 'Ciclo Fim deve ser maior ou igual ao Ciclo Início.'})

        # Detectar sobreposição com faixas existentes do mesmo contrato
        if self.contrato_id:
            fim_self = self.ciclo_fim if self.ciclo_fim is not None else 999999
            outras = TabelaJurosContrato.objects.filter(
                contrato_id=self.contrato_id
            ).exclude(pk=self.pk or None)
            for outra in outras:
                fim_outra = outra.ciclo_fim if outra.ciclo_fim is not None else 999999
                if self.ciclo_inicio <= fim_outra and outra.ciclo_inicio <= fim_self:
                    raise ValidationError(
                        f'A faixa de ciclos {self.ciclo_inicio}–{self.ciclo_fim or "∞"} '
                        f'sobrepõe a faixa existente {outra.ciclo_inicio}–{outra.ciclo_fim or "∞"}. '
                        'Ajuste os ciclos para que não haja sobreposição.'
                    )

    @classmethod
    def get_juros_para_ciclo(cls, contrato, ciclo):
        """
        Retorna a taxa de juros mensal configurada para um dado ciclo de reajuste.
        Retorna None se não houver tabela configurada para o contrato/ciclo.
        """
        faixa = cls.objects.filter(
            contrato=contrato,
            ciclo_inicio__lte=ciclo,
        ).filter(
            models.Q(ciclo_fim__gte=ciclo) | models.Q(ciclo_fim__isnull=True)
        ).order_by('-ciclo_inicio').first()

        return faixa.juros_mensal if faixa else None


class PrestacaoIntermediaria(TimeStampedModel):
    """
    Modelo para prestações intermediárias do contrato.

    Prestações intermediárias são parcelas adicionais com valores maiores
    que vencem em meses específicos do contrato (ex: mês 6, 12, 18...).
    Um contrato pode ter até 30 prestações intermediárias.
    """

    contrato = models.ForeignKey(
        Contrato,
        on_delete=models.CASCADE,
        related_name='intermediarias',
        verbose_name='Contrato'
    )
    numero_sequencial = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        verbose_name='Número Sequencial',
        help_text='Número da intermediária (1 a 30)'
    )
    mes_vencimento = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(360)],
        verbose_name='Mês de Vencimento',
        help_text='Mês relativo ao início do contrato (ex: 6 = sexto mês)'
    )
    valor = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
        verbose_name='Valor',
        help_text='Valor da prestação intermediária'
    )

    # Status de pagamento
    paga = models.BooleanField(
        default=False,
        verbose_name='Paga'
    )
    data_pagamento = models.DateField(
        null=True,
        blank=True,
        verbose_name='Data de Pagamento'
    )
    valor_pago = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='Valor Pago'
    )

    # Vinculação com parcela (quando gerada)
    parcela_vinculada = models.OneToOneField(
        'financeiro.Parcela',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='intermediaria_origem',
        verbose_name='Parcela Vinculada',
        help_text='Parcela gerada para esta intermediária'
    )

    # Valor reajustado (após aplicação de índices)
    valor_reajustado = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='Valor Reajustado',
        help_text='Valor após aplicação de reajustes'
    )

    observacoes = models.TextField(
        blank=True,
        verbose_name='Observações'
    )

    class Meta:
        verbose_name = 'Prestação Intermediária'
        verbose_name_plural = 'Prestações Intermediárias'
        ordering = ['contrato', 'numero_sequencial']
        unique_together = [['contrato', 'numero_sequencial']]
        indexes = [
            models.Index(fields=['contrato', 'mes_vencimento']),
            models.Index(fields=['paga']),
        ]

    def __str__(self):
        return f"Intermediária {self.numero_sequencial} - Mês {self.mes_vencimento} - Contrato {self.contrato.numero_contrato}"

    def clean(self):
        """Validações de negócio da prestação intermediária"""
        super().clean()
        errors = {}

        # Validar número sequencial (1 a 30)
        if self.numero_sequencial:
            if self.numero_sequencial < 1 or self.numero_sequencial > 30:
                errors['numero_sequencial'] = 'O número sequencial deve estar entre 1 e 30.'

        # Validar mês de vencimento dentro do prazo do contrato
        if self.mes_vencimento and hasattr(self, 'contrato') and self.contrato:
            if self.mes_vencimento > self.contrato.numero_parcelas:
                errors['mes_vencimento'] = f'O mês de vencimento não pode exceder o prazo do contrato ({self.contrato.numero_parcelas} meses).'

        # Validar que não ultrapassa o limite de intermediárias do contrato
        if hasattr(self, 'contrato') and self.contrato:
            limite = self.contrato.quantidade_intermediarias
            if limite and self.numero_sequencial and self.numero_sequencial > limite:
                errors['numero_sequencial'] = f'O contrato permite no máximo {limite} prestações intermediárias.'

        # Validar valor mínimo
        if self.valor is not None and self.valor <= Decimal('0'):
            errors['valor'] = 'O valor da intermediária deve ser maior que zero.'

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Override do save para executar validações"""
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def valor_atual(self):
        """Retorna o valor atual (reajustado ou original)"""
        return self.valor_reajustado if self.valor_reajustado else self.valor

    @property
    def data_vencimento(self):
        """Calcula a data de vencimento baseada no mês relativo"""
        from dateutil.relativedelta import relativedelta
        data_base = self.contrato.data_primeiro_vencimento
        return data_base + relativedelta(months=self.mes_vencimento - 1)

    @property
    def data_vencimento_efetiva(self):
        """
        D07: vencimento efetivo da intermediária — o da parcela vinculada,
        quando já existe (pode ter sido ajustado), senão o calculado pelo
        mês relativo. É ele que define a competência da intermediária.
        """
        pv = self.parcela_vinculada
        if pv is not None and pv.data_vencimento:
            return pv.data_vencimento
        return self.data_vencimento

    @property
    def ciclo_reajuste(self):
        """Retorna o ciclo de reajuste desta intermediária"""
        return self.contrato.calcular_ciclo_parcela(self.mes_vencimento)

    def gerar_parcela(self):
        """
        Gera uma parcela vinculada a esta intermediária.

        Returns:
            Parcela: A parcela gerada ou None se já existir
        """
        if self.parcela_vinculada:
            return self.parcela_vinculada

        from financeiro.models import Parcela

        # numero_parcela usa offset além das NORMAL para não conflitar com
        # unique_together = [['contrato', 'numero_parcela']] da model Parcela.
        numero_inter = self.contrato.numero_parcelas + self.numero_sequencial
        parcela = Parcela.objects.create(
            contrato=self.contrato,
            numero_parcela=numero_inter,
            data_vencimento=self.data_vencimento,
            valor_original=self.valor,
            valor_atual=self.valor_atual,
            tipo_parcela=TipoPrestacao.INTERMEDIARIA,
            ciclo_reajuste=self.ciclo_reajuste,
        )

        self.parcela_vinculada = parcela
        self.save(update_fields=['parcela_vinculada'])

        return parcela

    def aplicar_reajuste(self, percentual):
        """
        Aplica reajuste no valor da intermediária.

        Args:
            percentual: Percentual de reajuste (ex: 5.5 para 5,5%)
        """
        if self.paga:
            return

        valor_base = self.valor_reajustado if self.valor_reajustado else self.valor
        fator = 1 + (Decimal(str(percentual)) / 100)
        self.valor_reajustado = (valor_base * fator).quantize(Decimal('0.01'))
        self.save(update_fields=['valor_reajustado'])

        # Atualizar parcela vinculada se existir
        if self.parcela_vinculada:
            self.parcela_vinculada.valor_atual = self.valor_reajustado
            self.parcela_vinculada.save(update_fields=['valor_atual'])

        # Item 2.5: Registrar historico do reajuste
        HistoricoReajusteIntermediaria.objects.create(
            intermediaria=self,
            percentual=percentual,
            valor_anterior=valor_base,
            valor_novo=self.valor_reajustado
        )


class HistoricoReajusteIntermediaria(models.Model):
    """
    Item 2.5 do Roadmap: Historico de valores originais vs reajustados
    nas prestacoes intermediarias.

    Registra cada reajuste aplicado em uma intermediaria para
    auditoria e rastreabilidade.
    """
    intermediaria = models.ForeignKey(
        PrestacaoIntermediaria,
        on_delete=models.CASCADE,
        related_name='historico_reajustes',
        verbose_name='Intermediaria'
    )
    data_reajuste = models.DateTimeField(
        auto_now_add=True,
        verbose_name='Data do Reajuste'
    )
    percentual = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        verbose_name='Percentual Aplicado (%)'
    )
    valor_anterior = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name='Valor Anterior'
    )
    valor_novo = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        verbose_name='Valor Apos Reajuste'
    )

    class Meta:
        verbose_name = 'Historico de Reajuste de Intermediaria'
        verbose_name_plural = 'Historicos de Reajustes de Intermediarias'
        ordering = ['intermediaria', '-data_reajuste']

    def __str__(self):
        return f"Reajuste {self.percentual}% em {self.intermediaria} - {self.data_reajuste.strftime('%d/%m/%Y')}"

    @property
    def diferenca(self):
        """Diferenca entre valor novo e anterior"""
        return self.valor_novo - self.valor_anterior

    @property
    def fator_reajuste(self):
        """Fator multiplicador aplicado"""
        if self.valor_anterior == 0:
            return Decimal('1')
        return self.valor_novo / self.valor_anterior


class MinutaContrato(TimeStampedModel):
    """
    Roadmap 34.2: Versionamento de minutas de contrato.

    Permite registrar versões da minuta do contrato para rastreabilidade legal,
    atendendo ao requisito de versionamento de cláusulas contratuais.
    """
    contrato = models.ForeignKey(
        Contrato,
        on_delete=models.CASCADE,
        related_name='minutas',
        verbose_name='Contrato'
    )
    versao = models.CharField(
        max_length=20,
        verbose_name='Versão',
        help_text='Ex: v1, v2, 2024-01'
    )
    titulo = models.CharField(
        max_length=200,
        verbose_name='Título'
    )
    conteudo = models.TextField(
        verbose_name='Conteúdo',
        help_text='Texto completo da minuta ou descrição das alterações desta versão'
    )
    ativa = models.BooleanField(
        default=True,
        verbose_name='Versão Ativa',
        help_text='Somente a versão ativa é considerada a minuta vigente do contrato'
    )

    class Meta:
        verbose_name = 'Minuta de Contrato'
        verbose_name_plural = 'Minutas de Contrato'
        ordering = ['-criado_em']
        unique_together = [('contrato', 'versao')]

    def __str__(self):
        ativa_str = ' ✓' if self.ativa else ''
        return f"Minuta {self.versao}{ativa_str} — {self.contrato.numero_contrato}"

    def save(self, *args, **kwargs):
        from django.db import transaction
        if self.ativa:
            with transaction.atomic():
                # Trava as minutas ativas do contrato antes de desativá-las
                # para evitar que duas chamadas concorrentes resultem em
                # múltiplas minutas com ativa=True.
                list(
                    MinutaContrato.objects.select_for_update().filter(
                        contrato=self.contrato, ativa=True
                    ).exclude(pk=self.pk)
                )
                MinutaContrato.objects.filter(
                    contrato=self.contrato, ativa=True
                ).exclude(pk=self.pk).update(ativa=False)
                super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)


# ─────────────────────────────────────────────────────────────────────────────
# Importação de Contratos via IA
# ─────────────────────────────────────────────────────────────────────────────

class StatusImportacao(models.TextChoices):
    PENDENTE  = 'PENDENTE',  'Aguardando extração'
    EXTRAINDO = 'EXTRAINDO', 'Extraindo dados...'
    REVISAO   = 'REVISAO',   'Aguardando revisão'
    CONCLUIDO = 'CONCLUIDO', 'Concluído'
    ERRO      = 'ERRO',      'Erro na extração'


class ContratoImportacao(TimeStampedModel):
    """Controla o ciclo de importação de contratos via IA (upload → extração → revisão → criação)."""

    arquivo_bytes = models.BinaryField(
        null=True,
        blank=True,
        verbose_name='Arquivo (bytes)',
        help_text='Bytes do primeiro arquivo enviado — armazenado em BD (sem dependência de disco)',
    )
    arquivo_nome = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Nome do arquivo original',
    )
    status = models.CharField(
        max_length=20,
        choices=StatusImportacao.choices,
        default=StatusImportacao.PENDENTE,
        verbose_name='Status',
    )
    dados_extraidos = models.JSONField(
        null=True, blank=True,
        verbose_name='Dados Extraídos',
    )
    erros_extracao = models.TextField(
        blank=True,
        verbose_name='Erros de Extração',
    )
    contrato_criado = models.OneToOneField(
        'Contrato',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='importacao_origem',
        verbose_name='Contrato Criado',
    )
    criado_por = models.ForeignKey(
        'auth.User',
        on_delete=models.SET_NULL,
        null=True,
        related_name='importacoes_contrato',
        verbose_name='Importado por',
    )

    class Meta:
        verbose_name = 'Importação de Contrato'
        verbose_name_plural = 'Importações de Contratos'
        ordering = ['-criado_em']

    def __str__(self):
        return f'Importação #{self.pk} — {self.get_status_display()}'
