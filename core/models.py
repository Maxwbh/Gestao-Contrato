"""
Modelos principais do sistema de Gestão de Contratos

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
Empresa: M&S do Brasil LTDA
"""
from django.db import models
from django.db.models import Q
from decimal import Decimal
from django.core.validators import (
    EmailValidator, RegexValidator, MinValueValidator, MaxValueValidator,
)


class TimeStampedModel(models.Model):
    """Modelo abstrato para adicionar timestamps a outros modelos"""
    criado_em = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')
    atualizado_em = models.DateTimeField(auto_now=True, verbose_name='Atualizado em')

    class Meta:
        abstract = True


class Contabilidade(TimeStampedModel):
    """Modelo para representar a Contabilidade que gerencia os loteamentos"""
    nome = models.CharField(max_length=200, verbose_name='Nome da Contabilidade')
    razao_social = models.CharField(max_length=200, verbose_name='Razão Social')
    cnpj = models.CharField(
        max_length=20,
        unique=True,
        blank=True,
        null=True,
        verbose_name='CNPJ',
        help_text='Opcional. Suporta formato numérico atual e alfanumérico (preparado para 2026)'
    )
    endereco = models.TextField(verbose_name='Endereço')
    telefone = models.CharField(max_length=20, verbose_name='Telefone')
    email = models.EmailField(validators=[EmailValidator()], verbose_name='E-mail')
    responsavel = models.CharField(max_length=200, verbose_name='Responsável')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Contabilidade'
        verbose_name_plural = 'Contabilidades'
        ordering = ['nome']

    def __str__(self):
        return self.nome


# ============================================================
# Choices para Configurações de Boleto
# ============================================================

class TipoValor(models.TextChoices):
    """Tipos de valor para multa, juros e desconto"""
    PERCENTUAL = 'PERCENTUAL', 'Percentual (%)'
    REAL = 'REAL', 'Valor em Reais (R$)'


class TipoTitulo(models.TextChoices):
    """Tipos de título para boleto bancário"""
    AP = 'AP', 'AP - Apólice de Seguro'
    BDP = 'BDP', 'BDP - Boleto de Proposta'
    CC = 'CC', 'CC - Cartão de Crédito'
    CH = 'CH', 'CH - Cheque'
    CPR = 'CPR', 'CPR - Cédula de Produto Rural'
    DAE = 'DAE', 'DAE - Dívida Ativa de Estado'
    DAM = 'DAM', 'DAM - Dívida Ativa de Município'
    DAU = 'DAU', 'DAU - Dívida Ativa da União'
    DD = 'DD', 'DD - Documento de Dívida'
    DM = 'DM', 'DM - Duplicata Mercantil'
    DMI = 'DMI', 'DMI - Duplicata Mercantil para Indicação'
    DR = 'DR', 'DR - Duplicata Rural'
    DS = 'DS', 'DS - Duplicata de Serviço'
    DSI = 'DSI', 'DSI - Duplicata de Serviço para Indicação'
    EC = 'EC', 'EC - Encargos Condominiais'
    FAT = 'FAT', 'FAT - Fatura'
    LC = 'LC', 'LC - Letra de Câmbio'
    ME = 'ME', 'ME - Mensalidade Escolar'
    NCC = 'NCC', 'NCC - Nota de Crédito Comercial'
    NCE = 'NCE', 'NCE - Nota de Crédito à Exportação'
    NCI = 'NCI', 'NCI - Nota de Crédito Industrial'
    NCR = 'NCR', 'NCR - Nota de Crédito Rural'
    ND = 'ND', 'ND - Nota de Débito'
    NF = 'NF', 'NF - Nota Fiscal'
    NP = 'NP', 'NP - Nota Promissória'
    NPR = 'NPR', 'NPR - Nota Promissória Rural'
    NS = 'NS', 'NS - Nota de Seguro'
    OUTROS = 'O', 'O - Outros'
    PC = 'PC', 'PC - Parcela de Consórcio'
    RC = 'RC', 'RC - Recibo'
    TM = 'TM', 'TM - Triplicata Mercantil'
    TS = 'TS', 'TS - Triplicata de Serviço'
    W = 'W', 'W - Warrant'


class LayoutCNAB(models.TextChoices):
    """Layouts de arquivo CNAB"""
    CNAB_240 = 'CNAB_240', 'Layout 240'
    CNAB_400 = 'CNAB_400', 'Layout 400'
    CNAB_444 = 'CNAB_444', 'Layout 444 (CNAB 400 + Chave NFE)'


class ProviderBoleto(models.TextChoices):
    """
    Provedor de emissão de boletos / cobrança registrada.

    Os bancos C6 (336) e Sicoob (756) existem nos DOIS modos do gateway:

      • **offline** — motor **pyCobrança** (boleto/CNAB, sem credencial de
        banco; sucessor do BRCobrança/Ruby). No sistema, é a conta com
        `provider='pycobranca'` — valor mantido por compatibilidade com os
        dados já gravados; a emissão em massa usa POST /api/boleto/multi.
      • **próprio** — REST registrado no banco (OAuth2 + mTLS), exige
        credenciais e `*_REGISTERED_READY=true` no gateway. No sistema, é a
        conta com `provider='c6'|'sicoob'`; a emissão é individual (POST
        /cobranca), pois cada boleto é registrado no banco.

    Ou seja: escolher C6/Sicoob aqui significa **cobrança registrada**; para
    usar esses bancos apenas no fluxo offline/CNAB, mantenha `brcobranca`.
    """
    PYCOBRANCA = 'pycobranca', 'pyCobrança (motor offline — boleto/CNAB)'
    C6 = 'c6', 'C6 Bank (cobrança registrada)'
    SICOOB = 'sicoob', 'Sicoob (cobrança registrada)'
    INTER = 'inter', 'Banco Inter (cobrança registrada)'


# Valor legado do modo offline (antes do motor migrar de BRCobrança/Ruby para
# pyCobrança/Python). Ainda aceito na entrada (APIs/forms/imports) e convertido
# para `pycobranca`; os dados já gravados foram migrados em
# core.migrations.0026 / financeiro.migrations.0026.
PROVIDER_OFFLINE_LEGADO = 'brcobranca'


def normalizar_provider(valor) -> str:
    """Normaliza o provider recebido de fora: vazio ou legado → `pycobranca`."""
    v = (valor or '').strip().lower()
    if not v or v == PROVIDER_OFFLINE_LEGADO:
        return ProviderBoleto.PYCOBRANCA
    return v


class MetodoCobranca(models.TextChoices):
    """Método de cobrança oferecido/escolhido (Boleto-API)."""
    BOLETO = 'boleto', 'Boleto registrado'
    CARNE = 'carne', 'Carnê'
    BOLETO_PIX = 'bolepix', 'Boleto + Pix (BoletoPix)'
    PIX_AUTOMATICO = 'pix_automatico', 'Pix Automático (débito recorrente)'
    CHECKOUT = 'checkout', 'Link de pagamento (cartão/Pix)'


class JurosParcelamento(models.TextChoices):
    """Quem paga o juro do parcelamento no cartão (checkout — juros_por)."""
    EMISSOR = 'emissor', 'Pagador paga o juro (imobiliária recebe o valor cheio)'
    LOJA = 'loja', 'Imobiliária absorve (pagador vê "sem juros")'


class ModeloBoleto(models.TextChoices):
    """Layout do PDF do boleto emitido pela conta."""
    SIMPLES = 'simples', 'Simples'
    MODERNO = 'moderno', 'Moderno'


def default_metodos_cobranca():
    """Default do campo Imobiliaria.metodos_cobranca (mutável → callable)."""
    return [MetodoCobranca.BOLETO]


class ModoCobranca(models.TextChoices):
    """O que a conta usa para cobrar. O banco é outro campo (`banco`)."""
    OFFLINE = 'offline', 'Off-line (motor offline — boleto/CNAB)'
    ONLINE = 'online', 'On-line (cobrança registrada no banco)'


def provider_online_do_banco(banco) -> str:
    """Provedor on-line do banco ('c6', 'sicoob', 'inter') ou '' se não houver."""
    for p in PROVIDERS_POR_BANCO.get(str(banco or ''), ()):
        if p != ProviderBoleto.PYCOBRANCA:
            return str(p)
    return ''


# Bancos → provedores de cobrança compatíveis (para validação banco↔provider).
# Bancos fora do mapa aceitam apenas BRCobrança (CNAB local).
PROVIDERS_POR_BANCO = {
    '336': {ProviderBoleto.C6, ProviderBoleto.PYCOBRANCA},      # C6 Bank
    '756': {ProviderBoleto.SICOOB, ProviderBoleto.PYCOBRANCA},  # Sicoob / Bancoob
    # Banco Inter: só On-line. O motor offline (pyCobrança) não emite boleto do
    # Inter (financeiro.services.bancos.BANCOS_SUPORTADOS não tem o 077).
    '077': {ProviderBoleto.INTER},
}

# Bancos que só têm cobrança On-line (sem o motor offline): a tela esconde o Off-line.
BANCOS_SO_ONLINE = tuple(sorted(
    b for b, provs in PROVIDERS_POR_BANCO.items() if ProviderBoleto.PYCOBRANCA not in provs))

# Métodos de cobrança habilitáveis por provider (dupla Banco/Provider). O
# método fica DENTRO da conta bancária; só os listados aqui podem ser marcados
# conforme o provider da conta:
#   • pycobranca (OFFLINE): Boleto off-line (Boleto/Carnê — mesmo método, muda
#     só o layout do PDF);
#   • C6 e Sicoob (ONLINE/registrados): Boleto on-line (BoletoPix), Pix
#     Automático e Link de pagamento (cartão/Pix). BoletoPix exige provider
#     online (não existe no offline).
METODOS_POR_PROVIDER = {
    ProviderBoleto.PYCOBRANCA: {MetodoCobranca.BOLETO, MetodoCobranca.CARNE},
    ProviderBoleto.C6: {
        MetodoCobranca.BOLETO_PIX, MetodoCobranca.PIX_AUTOMATICO, MetodoCobranca.CHECKOUT,
    },
    ProviderBoleto.SICOOB: {
        MetodoCobranca.BOLETO_PIX, MetodoCobranca.PIX_AUTOMATICO, MetodoCobranca.CHECKOUT,
    },
    ProviderBoleto.INTER: {
        MetodoCobranca.BOLETO_PIX, MetodoCobranca.PIX_AUTOMATICO, MetodoCobranca.CHECKOUT,
    },
}


def metodos_default_provider(provider) -> list:
    """
    Métodos habilitados por padrão ao cadastrar uma conta desse provider:
    o boleto do provider (offline → boleto+carnê; online → BoletoPix). Pix
    Automático e Link de pagamento ficam como opt-in no modal.
    """
    prov = normalizar_provider(provider)
    if prov == ProviderBoleto.PYCOBRANCA:
        return [MetodoCobranca.BOLETO, MetodoCobranca.CARNE]
    if MetodoCobranca.BOLETO_PIX in METODOS_POR_PROVIDER.get(prov, set()):
        return [MetodoCobranca.BOLETO_PIX]
    return []


def sanitizar_metodos_conta(provider, metodos) -> list:
    """
    Filtra a lista de métodos para os suportados pelo provider e mantém a regra
    Boleto↔Carnê (andam juntos). Retorna lista ordenada e sem duplicatas.
    """
    prov = normalizar_provider(provider)
    suportados = METODOS_POR_PROVIDER.get(prov, set())
    sel = {m for m in (metodos or []) if m in suportados}
    if MetodoCobranca.BOLETO in suportados:
        if MetodoCobranca.BOLETO in sel or MetodoCobranca.CARNE in sel:
            sel |= {MetodoCobranca.BOLETO, MetodoCobranca.CARNE}
    return sorted(str(m) for m in sel)

# Carnê não é opção independente: acompanha o Boleto off-line (mesmo método).
# Rótulos dos métodos no contexto da CONTA (grade e modal).
METODO_LABEL_CONTA = {
    MetodoCobranca.BOLETO: 'Boleto off-line (Boleto/Carnê)',
    MetodoCobranca.BOLETO_PIX: 'Boleto on-line (BoletoPix)',
    MetodoCobranca.PIX_AUTOMATICO: 'Pix Automático',
    MetodoCobranca.CHECKOUT: 'Link de pagamento (cartão/Pix)',
}


def metodos_por_provider_serializavel() -> dict:
    """Mapa {provider: [{value,label}...]} para o front montar os checkboxes."""
    out = {}
    for prov, metodos in METODOS_POR_PROVIDER.items():
        itens = [m for m in metodos if m != MetodoCobranca.CARNE]
        out[str(prov)] = sorted(
            ({'value': str(m), 'label': METODO_LABEL_CONTA.get(m, str(m))} for m in itens),
            key=lambda d: d['value'])
    return out

# account_config (sem segredos) por provider: chaves obrigatórias e opcionais.
# Usado como schema de referência e por ContaBancaria.account_config_faltando()
# (validação branda para onboarding — NÃO é enforced no clean()).
ACCOUNT_CONFIG_SCHEMA = {
    ProviderBoleto.C6: {
        'obrigatorias': ['billing_scheme'],
        'opcionais': ['chave_pix'],
    },
    ProviderBoleto.SICOOB: {
        'obrigatorias': ['numeroCliente', 'codigoModalidade', 'numeroContaCorrente'],
        'opcionais': ['chave_pix'],
    },
    # Inter: a conta é identificada pelas credenciais (client_id e certificado);
    # não há parâmetro obrigatório (decisão de 12/2026).
    ProviderBoleto.INTER: {
        'obrigatorias': [],
        'opcionais': ['chave_pix'],
    },
    ProviderBoleto.PYCOBRANCA: {
        'obrigatorias': [],
        'opcionais': [],
    },
}


class Imobiliaria(TimeStampedModel):
    """Modelo para representar a Imobiliária/Beneficiário do contrato (PF ou PJ)"""

    TIPO_PESSOA_CHOICES = [
        ('PJ', 'Pessoa Jurídica'),
        ('PF', 'Pessoa Física'),
    ]

    contabilidade = models.ForeignKey(
        Contabilidade,
        on_delete=models.PROTECT,
        related_name='imobiliarias',
        verbose_name='Contabilidade'
    )
    tipo_pessoa = models.CharField(
        max_length=2,
        choices=TIPO_PESSOA_CHOICES,
        default='PJ',
        verbose_name='Tipo de Pessoa',
        help_text='PJ = Empresa/Imobiliária · PF = Vendedor Pessoa Física'
    )
    nome = models.CharField(
        max_length=200,
        verbose_name='Nome / Nome Completo',
        help_text='Razão Social para PJ ou Nome Completo para PF'
    )
    razao_social = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Razão Social / Nome Fantasia',
        help_text='Razão social ou nome fantasia (opcional para PF)'
    )
    cnpj = models.CharField(
        max_length=20,
        unique=True,
        blank=True,
        null=True,
        verbose_name='CNPJ',
        help_text='Obrigatório para pessoa jurídica. Aceita também o CNPJ alfanumérico.'
    )
    cpf = models.CharField(
        max_length=14,
        blank=True,
        null=True,
        verbose_name='CPF',
        help_text='Obrigatório para vendedor Pessoa Física (formato XXX.XXX.XXX-XX)'
    )

    # Dados de Endereço (estruturado)
    cep = models.CharField(
        max_length=9,
        blank=True,
        verbose_name='CEP',
    )
    logradouro = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Logradouro'
    )
    numero = models.CharField(
        max_length=10,
        blank=True,
        verbose_name='Número'
    )
    complemento = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Complemento'
    )
    bairro = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Bairro'
    )
    cidade = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Cidade'
    )
    estado = models.CharField(
        max_length=2,
        blank=True,
        verbose_name='UF',
        choices=[
            ('AC', 'Acre'), ('AL', 'Alagoas'), ('AP', 'Amapá'), ('AM', 'Amazonas'),
            ('BA', 'Bahia'), ('CE', 'Ceará'), ('DF', 'Distrito Federal'), ('ES', 'Espírito Santo'),
            ('GO', 'Goiás'), ('MA', 'Maranhão'), ('MT', 'Mato Grosso'), ('MS', 'Mato Grosso do Sul'),
            ('MG', 'Minas Gerais'), ('PA', 'Pará'), ('PB', 'Paraíba'), ('PR', 'Paraná'),
            ('PE', 'Pernambuco'), ('PI', 'Piauí'), ('RJ', 'Rio de Janeiro'), ('RN', 'Rio Grande do Norte'),
            ('RS', 'Rio Grande do Sul'), ('RO', 'Rondônia'), ('RR', 'Roraima'), ('SC', 'Santa Catarina'),
            ('SP', 'São Paulo'), ('SE', 'Sergipe'), ('TO', 'Tocantins'),
        ]
    )

    logo = models.ImageField(
        upload_to='imobiliarias/logos/',
        blank=True,
        null=True,
        verbose_name='Logo',
        help_text='PNG ou JPG, máx. 2 MB. Recomendado: fundo transparente.'
    )
    cor_marca = models.CharField(
        max_length=6,
        blank=True,
        verbose_name='Cor de Marca',
        help_text='Hex RRGGBB sem # (ex: 1A4E8C). Cor de destaque nos boletos Prawn.'
    )
    rodape_contato = models.CharField(
        max_length=120,
        blank=True,
        verbose_name='Rodapé de Contato',
        help_text='Linha de contato no rodapé do boleto. Ex: Tel: (31) 3773-1234 | contato@empresa.com.br'
    )
    marca_dagua = models.CharField(
        max_length=60,
        blank=True,
        verbose_name="Marca d'Água",
        help_text='Texto antifraude diagonal no boleto (opcional, máx. 60 chars).'
    )

    # Dados de Contato (mantido para compatibilidade)
    endereco = models.TextField(
        blank=True,
        verbose_name='Endereço Completo (legacy)',
        help_text='Campo legado - use os campos separados acima'
    )
    telefone = models.CharField(max_length=20, verbose_name='Telefone')
    email = models.EmailField(validators=[EmailValidator()], verbose_name='E-mail')
    responsavel_financeiro = models.CharField(
        max_length=200,
        verbose_name='Responsável Financeiro'
    )
    banco = models.CharField(max_length=100, blank=True, verbose_name='Banco')
    agencia = models.CharField(max_length=20, blank=True, verbose_name='Agência')
    conta = models.CharField(max_length=20, blank=True, verbose_name='Conta')
    pix = models.CharField(max_length=100, blank=True, verbose_name='Chave PIX')

    # ============================================================
    # Configurações Padrão para Geração de Boletos
    # ============================================================

    # Multa
    tipo_valor_multa = models.CharField(
        max_length=10,
        choices=TipoValor.choices,
        default=TipoValor.PERCENTUAL,
        verbose_name='Tipo de Multa'
    )
    percentual_multa_padrao = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Multa Padrão',
        help_text='Em % ou R$, conforme o tipo escolhido.'
    )

    # Juros
    tipo_valor_juros = models.CharField(
        max_length=10,
        choices=TipoValor.choices,
        default=TipoValor.PERCENTUAL,
        verbose_name='Tipo de Juros'
    )
    percentual_juros_padrao = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=0,
        verbose_name='Juros ao Dia Padrão',
        help_text='Por dia de atraso, em % ou R$, conforme o tipo. Referência: 0,0333% ao dia ≈ 1% ao mês.'
    )

    # Dias sem encargos
    dias_para_encargos_padrao = models.IntegerField(
        default=0,
        verbose_name='Dias sem Encargos',
        help_text='Dias após o vencimento sem cobrar multa e juros.'
    )

    # Opções de Boleto
    boleto_sem_valor = models.BooleanField(
        default=False,
        verbose_name='Permite Boleto sem Valor'
    )
    parcela_no_documento = models.BooleanField(
        default=False,
        verbose_name='Parcela no Documento',
        help_text='Incluir número da parcela no campo Documento'
    )
    campo_desconto_abatimento_pdf = models.BooleanField(
        default=False,
        verbose_name='Desconto no PDF',
        help_text='Mostrar desconto no campo "Desconto/Abatimento" do boleto'
    )

    # Desconto 1
    tipo_valor_desconto = models.CharField(
        max_length=10,
        choices=TipoValor.choices,
        default=TipoValor.PERCENTUAL,
        verbose_name='Tipo de Desconto'
    )
    percentual_desconto_padrao = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='Desconto Padrão',
        help_text='Em % ou R$, conforme o tipo escolhido.'
    )
    dias_para_desconto_padrao = models.IntegerField(
        default=0,
        verbose_name='Dias para Desconto',
        help_text='Dias para conceder desconto até vencimento'
    )

    # Desconto 2
    tipo_valor_desconto2 = models.CharField(
        max_length=10,
        choices=TipoValor.choices,
        default=TipoValor.PERCENTUAL,
        verbose_name='Tipo de 2º Desconto'
    )
    desconto2_padrao = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='2º Desconto Padrão'
    )
    dias_para_desconto2_padrao = models.IntegerField(
        default=0,
        verbose_name='Dias para 2º Desconto'
    )

    # Desconto 3
    tipo_valor_desconto3 = models.CharField(
        max_length=10,
        choices=TipoValor.choices,
        default=TipoValor.PERCENTUAL,
        verbose_name='Tipo de 3º Desconto'
    )
    desconto3_padrao = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name='3º Desconto Padrão'
    )
    dias_para_desconto3_padrao = models.IntegerField(
        default=0,
        verbose_name='Dias para 3º Desconto'
    )

    # Instrução e Tipo de Título
    instrucao_padrao = models.CharField(
        max_length=255,
        blank=True,
        verbose_name='Instrução Padrão',
        help_text='Uma linha no espaço instrução ao caixa'
    )
    tipo_titulo = models.CharField(
        max_length=5,
        choices=TipoTitulo.choices,
        default=TipoTitulo.RC,
        verbose_name='Tipo do Título',
        help_text='Tipo de título para emissão de boletos'
    )
    aceite = models.BooleanField(
        default=False,
        verbose_name='Aceite'
    )

    # Métodos de cobrança oferecidos por esta imobiliária (lista multi-seleção).
    # Restringe o que cada contrato pode escolher (Contrato.metodo_cobranca).
    metodos_cobranca = models.JSONField(
        default=default_metodos_cobranca,
        blank=True,
        verbose_name='Métodos de Cobrança Disponíveis',
        help_text='Métodos habilitados: boleto, carne, bolepix, pix_automatico.',
    )
    checkout_juros_por = models.CharField(
        max_length=10,
        choices=JurosParcelamento.choices,
        default=JurosParcelamento.EMISSOR,
        verbose_name='Juros do parcelamento no cartão',
        help_text='No link de pagamento (checkout): quem paga o juro do '
                  'parcelamento no cartão de crédito.',
    )
    checkout_max_parcelas = models.PositiveSmallIntegerField(
        default=12,
        validators=[MinValueValidator(1), MaxValueValidator(24)],
        verbose_name='Máximo de parcelas no cartão',
        help_text='Limite de parcelas oferecido no link de pagamento (1 a 24).',
    )
    checkout_valor_minimo_parcela = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Valor mínimo por parcela (cartão)',
        help_text='Valor mínimo de cada parcela no link. O nº de parcelas é '
                  'reduzido para respeitar este piso. 0 = sem piso.',
    )

    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Imobiliária'
        verbose_name_plural = 'Imobiliárias'
        ordering = ['nome']

    def __str__(self):
        return self.nome

    @property
    def nome_fantasia(self):
        """Compatibilidade: retorna razao_social como nome_fantasia"""
        return self.razao_social or ''

    def metodos_oferecidos(self) -> set:
        """
        Métodos efetivamente oferecidos pela imobiliária = união dos métodos
        habilitados nas suas contas ativas. Fonte de verdade após mover a
        seleção de métodos para dentro de cada conta (Banco/Provider).
        """
        oferecidos = set()
        if self.pk:
            for lst in (self.contas_bancarias.filter(ativo=True)
                        .values_list('metodos_habilitados', flat=True)):
                oferecidos |= {str(m) for m in (lst or [])}
        # Fallback legado: imobiliárias ainda não migradas (sem métodos nas
        # contas) usam o antigo campo Imobiliaria.metodos_cobranca.
        if not oferecidos:
            oferecidos = {str(m) for m in (self.metodos_cobranca or [])}
        # BoletoPix é um boleto (com QR Pix): quem oferece BoletoPix também pode
        # emitir boleto/carnê comuns. Expande para a família do boleto.
        if str(MetodoCobranca.BOLETO_PIX) in oferecidos:
            oferecidos |= {str(MetodoCobranca.BOLETO), str(MetodoCobranca.CARNE)}
        return oferecidos

    def metodo_habilitado(self, metodo) -> bool:
        """True se o método está habilitado em alguma conta desta imobiliária."""
        return str(metodo) in self.metodos_oferecidos()

    def metodos_disponiveis(self) -> set:
        """
        Métodos de cobrança tecnicamente possíveis para esta imobiliária, dado
        o(s) provider(s) das suas contas ativas (dupla Banco/Provider). Boleto e
        carnê (offline) são sempre possíveis; BoletoPix/Pix Automático/Link de
        pagamento dependem de conta C6/Sicoob. Usado para filtrar os métodos
        oferecidos no cadastro.
        """
        disponiveis = set(METODOS_POR_PROVIDER[ProviderBoleto.PYCOBRANCA])
        if self.pk:
            for prov in (self.contas_bancarias.filter(ativo=True)
                         .values_list('provider', flat=True).distinct()):
                disponiveis |= METODOS_POR_PROVIDER.get(prov, set())
        return {str(m) for m in disponiveis}

    def clean(self):
        from django.core.exceptions import ValidationError
        errors = {}
        if self.tipo_pessoa == 'PJ':
            if not self.cnpj:
                errors['cnpj'] = 'CNPJ é obrigatório para Pessoa Jurídica.'
        else:  # PF
            if not self.cpf:
                errors['cpf'] = 'CPF é obrigatório para Pessoa Física.'
        if errors:
            raise ValidationError(errors)

    @property
    def documento(self):
        """Retorna CNPJ para PJ ou CPF para PF."""
        return self.cnpj if self.tipo_pessoa == 'PJ' else self.cpf

    @property
    def is_pf(self):
        return self.tipo_pessoa == 'PF'


class BancoBrasil(models.TextChoices):
    """Lista de bancos brasileiros para contas bancárias"""
    BANCO_DO_BRASIL = '001', '001 - Banco do Brasil'
    BANCO_DO_NORDESTE = '004', '004 - Banco do Nordeste - BNB'
    BANESTES = '021', '021 - Banestes'
    SANTANDER = '033', '033 - Santander'
    BANRISUL = '041', '041 - Banrisul'
    BRB = '070', '070 - BRB - Banco de Brasília'
    BANCO_INTER = '077', '077 - Banco Inter'
    SISPRIME = '084', '084 - Sisprime'
    CECRED = '085', '085 - Cecred / Ailos'
    CREDISAN = '089', '089 - Credisan'
    CAIXA = '104', '104 - Caixa Econômica Federal'
    CRESOL = '133', '133 - Cresol'
    UNICRED = '136', '136 - Unicred'
    BTG_PACTUAL = '208', '208 - BTG Pactual'
    BANCO_ARBI = '213', '213 - Banco Arbi'
    BRADESCO = '237', '237 - Bradesco'
    ABC_BRASIL = '246', '246 - ABC Brasil'
    BMP = '274', '274 - BMP'
    C6_BANK = '336', '336 - C6 Bank'
    ITAU = '341', '341 - Itaú'
    MERCANTIL = '389', '389 - Mercantil do Brasil'
    HSBC = '399', '399 - HSBC'
    SAFRA = '422', '422 - Safra'
    BANCOOB = '756', '756 - Sicoob / Bancoob'
    SICREDI = '748', '748 - Sicredi'
    SOFISA = '637', '637 - Sofisa'
    DAYCOVAL = '707', '707 - Daycoval'
    NUBANK = '260', '260 - Nubank'
    PAGBANK = '290', '290 - PagBank / PagSeguro'
    MERCADO_PAGO = '323', '323 - Mercado Pago'
    STONE = '197', '197 - Stone'
    ASAAS = '461', '461 - Asaas'
    OUTROS = '000', '000 - Outros'


class ContaBancaria(TimeStampedModel):
    """Modelo para representar Contas Bancárias das Imobiliárias"""
    imobiliaria = models.ForeignKey(
        'Imobiliaria',
        on_delete=models.CASCADE,
        related_name='contas_bancarias',
        verbose_name='Imobiliária'
    )

    # Dados do Banco
    banco = models.CharField(
        max_length=3,
        choices=BancoBrasil.choices,
        verbose_name='Banco'
    )
    descricao = models.CharField(
        max_length=150,
        verbose_name='Descrição',
        help_text='Identificação da conta (ex: Conta Principal, Conta Boletos)'
    )
    principal = models.BooleanField(
        default=False,
        verbose_name='Conta Principal',
        help_text='Marque se esta é a conta principal'
    )

    # Dados da Conta
    agencia = models.CharField(
        max_length=10,
        verbose_name='Agência',
        help_text='Número da agência com dígito'
    )
    conta = models.CharField(
        max_length=20,
        verbose_name='Conta',
        help_text='Número da conta com dígito'
    )

    # Dados para Boleto (opcionais)
    convenio = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Convênio / Código do Cliente',
        help_text='Código do convênio para emissão de boletos'
    )
    carteira = models.CharField(
        max_length=5,
        blank=True,
        verbose_name='Carteira',
        help_text='Número da carteira de cobrança'
    )
    nosso_numero_atual = models.IntegerField(
        default=0,
        verbose_name='Nosso Número Atual',
        help_text='Sequencial atual do nosso número'
    )
    modalidade = models.CharField(
        max_length=5,
        blank=True,
        verbose_name='Modalidade'
    )

    # PIX
    tipo_pix = models.CharField(
        max_length=20,
        blank=True,
        choices=[
            ('CPF', 'CPF'),
            ('CNPJ', 'CNPJ'),
            ('EMAIL', 'E-mail'),
            ('TELEFONE', 'Telefone'),
            ('ALEATORIA', 'Chave Aleatória'),
        ],
        verbose_name='Tipo de Chave PIX'
    )
    chave_pix = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Chave PIX'
    )

    # Configurações de Cobrança
    cobranca_registrada = models.BooleanField(
        default=True,
        verbose_name='Cobrança Registrada'
    )

    # Provedor = Off-line / On-line; o banco é o campo `banco`. É o que o
    # cadastro mostra (e só para banco com cobrança on-line).
    modo_cobranca = models.CharField(
        max_length=10,
        choices=ModoCobranca.choices,
        default=ModoCobranca.OFFLINE,
        verbose_name='Provedor de Cobrança',
        help_text='Off-line = boleto/CNAB pelo motor offline; On-line = cobrança registrada no banco.',
    )
    # D03: conta com banco e provedor incoerentes passa a Off-line e fica
    # bloqueada para emissão até a conferência. O banco original nunca é
    # trocado; os valores anteriores ficam guardados para reversão.
    revisao_pendente = models.BooleanField(
        default=False,
        verbose_name='Revisão pendente',
        help_text='Emissão bloqueada até a conferência dos dados da conta.',
    )
    revisao_motivo = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Motivo da revisão',
    )
    revisao_dados_anteriores = models.JSONField(
        default=dict, blank=True,
        verbose_name='Dados anteriores à revisão',
        help_text='Banco, provedor e modo antes da correção automática (sem segredos).',
    )
    # Interno, DERIVADO de banco + modo no save(): 'pycobranca' (off-line) ou o
    # provedor on-line do banco ('c6', 'sicoob', 'inter'). Mantido porque a
    # emissão, a conciliação e o histórico das parcelas usam este valor.
    provider = models.CharField(
        max_length=20,
        choices=ProviderBoleto.choices,
        default=ProviderBoleto.PYCOBRANCA,
        verbose_name='Provedor interno (derivado)',
        help_text='Calculado de banco + modo de cobrança. Não editar.',
    )
    metodos_habilitados = models.JSONField(
        default=list,
        blank=True,
        verbose_name='Métodos de cobrança habilitados',
        help_text='Métodos que esta conta oferece (limitados ao provider): '
                  'offline → Boleto/Carnê; online → BoletoPix, Pix Automático, Link de pagamento.',
    )
    # --- Configuração dos meios de pagamento (por conta) ---
    # Boleto: modelo do PDF.
    modelo_boleto = models.CharField(
        max_length=10,
        choices=ModeloBoleto.choices,
        default=ModeloBoleto.SIMPLES,
        verbose_name='Modelo do boleto',
        help_text='Layout do PDF do boleto emitido por esta conta.',
    )
    # Pix: formas de oferta.
    pix_na_tela = models.BooleanField(
        default=False, verbose_name='Pix na tela',
        help_text='Exibe QR/copia-e-cola do Pix direto na tela / 2ª via.')
    pix_no_link = models.BooleanField(
        default=False, verbose_name='Oferecer Pix no link de pagamento',
        help_text='Inclui o Pix junto no link de pagamento (checkout).')
    # Cartão (Link de pagamento): política de parcelamento por conta. Vazio/0 →
    # herda o padrão da imobiliária.
    card_max_parcelas = models.PositiveSmallIntegerField(
        default=0, validators=[MaxValueValidator(24)],
        verbose_name='Máximo de parcelas (cartão)',
        help_text='0 = herda o padrão da imobiliária.')
    card_juros_por = models.CharField(
        max_length=10, choices=JurosParcelamento.choices, blank=True, default='',
        verbose_name='Juros do parcelamento (cartão)',
        help_text='Vazio = herda o padrão da imobiliária.')
    card_valor_minimo = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        verbose_name='Valor mínimo por parcela (cartão)',
        help_text='0 = herda o padrão da imobiliária.')
    account_config = models.JSONField(
        null=True,
        blank=True,
        verbose_name='Config. da Conta (Boleto-API)',
        help_text=(
            'Parâmetros bancários SEM segredos para o Boleto-API. '
            'C6: {"billing_scheme","chave_pix"}. '
            'Sicoob: {"numeroCliente","codigoModalidade","numeroContaCorrente","chave_pix"}. '
            'As credenciais (client_id/secret/.pfx/token) ficam cifradas em '
            '`credenciais_cifradas` (ver property `credenciais`).'
        ),
    )
    tenant_id = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Tenant ID (Boleto-API)',
        help_text='Identificador do tenant no Boleto-API. Obrigatório para provedores registrados.',
    )

    prazo_baixa = models.IntegerField(
        default=0,
        verbose_name='Prazo para Baixa (dias)',
        help_text='Prazo em dias para baixa/devolução do título após vencimento'
    )
    prazo_protesto = models.IntegerField(
        default=0,
        verbose_name='Prazo para Protesto (dias)',
        help_text='Prazo em dias para protesto. 0 = não protestar'
    )

    # Campos específicos por banco
    # Sicredi (748): posto e byte_idt são OBRIGATÓRIOS
    posto = models.CharField(
        max_length=2,
        blank=True,
        verbose_name='Posto (Sicredi)',
        help_text='Código do posto. Obrigatório para Sicredi (2 dígitos)'
    )
    byte_idt = models.CharField(
        max_length=1,
        blank=True,
        verbose_name='Byte IDT (Sicredi)',
        help_text='Byte de identificação. Obrigatório para Sicredi (1 dígito, geralmente "2")'
    )
    # Caixa Econômica (104): emissao e codigo_beneficiario são OBRIGATÓRIOS
    emissao = models.CharField(
        max_length=1,
        blank=True,
        verbose_name='Emissão (Caixa)',
        help_text='Tipo de emissão. Obrigatório para Caixa Econômica (1 dígito, geralmente "4")'
    )
    codigo_beneficiario = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Código Beneficiário (Caixa)',
        help_text='Código do beneficiário. Obrigatório para Caixa Econômica (geralmente igual ao convênio)'
    )

    # Configurações CNAB
    layout_cnab = models.CharField(
        max_length=10,
        choices=LayoutCNAB.choices,
        default=LayoutCNAB.CNAB_240,
        verbose_name='Layout CNAB',
        help_text='Layout dos arquivos CNAB'
    )
    numero_remessa_cnab_atual = models.IntegerField(
        default=0,
        verbose_name='Sequencial Remessa',
        help_text='Número sequencial da remessa CNAB'
    )

    # ── Boleto-API (stateless): credenciais do banco cifradas + token bapi_ ──
    # O produto guarda as credenciais de API do banco (C6/Sicoob) cifradas e as
    # envia ao gateway (POST /credenciais), que devolve o token `bapi_` de uso
    # diário — também guardado cifrado. Nunca em texto claro. Ver core.crypto.
    credenciais_cifradas = models.TextField(
        blank=True,
        default='',
        verbose_name='Credenciais do Banco (cifradas)',
        help_text='JSON cifrado das credenciais de API do banco. Use a property `credenciais`.',
    )
    bapi_token_cifrado = models.TextField(
        blank=True,
        default='',
        verbose_name='Token Boleto-API (cifrado)',
        help_text='Token bapi_ devolvido pelo gateway. Use a property `bapi_token`.',
    )
    bapi_token_criado_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Token Boleto-API criado em',
    )
    # Ambiente das chamadas ao banco feitas com o token desta conta: quem chama
    # decide (Cobrança_API ≥ 3.1). Sem informar, o serviço cadastra em
    # homologação — por isso o padrão aqui é homologação e a produção é uma
    # escolha explícita no cadastro da conta.
    boleto_api_ambiente = models.CharField(
        max_length=12,
        choices=[('homologacao', 'Homologação (sandbox do banco)'), ('producao', 'Produção')],
        default='homologacao',
        verbose_name='Ambiente da cobrança registrada',
    )
    # Inscrição dos eventos (liquidação, baixa) no Cobrança_API: um tenant por
    # conta, um segredo HMAC por tenant — guardado cifrado, nunca devolvido.
    evento_secret_cifrado = models.TextField(
        blank=True,
        default='',
        verbose_name='Segredo dos eventos (cifrado)',
        help_text='Segredo HMAC da inscrição de eventos. Use a property `evento_secret`.',
    )
    eventos_inscritos_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Eventos inscritos em',
    )

    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Conta Bancária'
        verbose_name_plural = 'Contas Bancárias'
        ordering = ['-principal', 'banco', 'descricao']

    def __str__(self):
        banco_nome = self.get_banco_display() if self.banco else 'Sem banco'
        return f"{banco_nome} - Ag: {self.agencia} Cc: {self.conta}"

    def save(self, *args, **kwargs):
        # Se marcada como principal, desmarcar outras
        if self.principal:
            ContaBancaria.objects.filter(
                imobiliaria=self.imobiliaria,
                principal=True
            ).exclude(pk=self.pk).update(principal=False)
        self.sincronizar_provider()
        _uf = kwargs.get('update_fields')
        if _uf is not None and {'provider', 'banco', 'modo_cobranca'} & set(_uf):
            # banco/modo/provider andam juntos: grava os três (e o tenant gerado).
            kwargs['update_fields'] = list(set(_uf) | {'provider', 'banco', 'modo_cobranca', 'tenant_id'})
        # Métodos habilitados: filtra ao provider (Boleto↔Carnê juntos). Vazio →
        # default do provider (boleto do provider).
        if self.metodos_habilitados:
            self.metodos_habilitados = sanitizar_metodos_conta(
                self.provider, self.metodos_habilitados)
        if not self.metodos_habilitados:
            self.metodos_habilitados = metodos_default_provider(self.provider)
        super().save(*args, **kwargs)
        self._prov_modo_inicial = (self.__dict__.get('provider'), self.__dict__.get('modo_cobranca'))

    def definir_modo(self, modo):
        """Aplica o modo escolhido no cadastro ('offline'/'online') e recalcula o
        provider interno a partir do banco."""
        self.modo_cobranca = (ModoCobranca.ONLINE if modo == ModoCobranca.ONLINE
                              else ModoCobranca.OFFLINE)
        self.provider = (provider_online_do_banco(self.banco)
                         if self.modo_cobranca == ModoCobranca.ONLINE else '') \
            or ProviderBoleto.PYCOBRANCA
        self.sincronizar_provider()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Estado carregado: diz se, no save(), quem mudou foi o provider ou o modo.
        self._prov_modo_inicial = (self.__dict__.get('provider'), self.__dict__.get('modo_cobranca'))

    def refresh_from_db(self, *args, **kwargs):
        super().refresh_from_db(*args, **kwargs)
        self._prov_modo_inicial = (self.__dict__.get('provider'), self.__dict__.get('modo_cobranca'))

    def sincronizar_provider(self):
        """
        Mantém `provider` (interno) coerente com banco + modo de cobrança.
          • mudou só o `provider` (código antigo, imports): ele decide o modo;
          • senão, o modo decide: on-line → provedor on-line do banco;
          • modo on-line em banco sem cobrança on-line volta a off-line.
        """
        prov = normalizar_provider(self.provider)
        prov_ini, modo_ini = getattr(self, '_prov_modo_inicial', (prov, self.modo_cobranca))
        prov_mudou = prov_ini is not None and prov != normalizar_provider(prov_ini)
        modo_mudou = modo_ini is not None and self.modo_cobranca != modo_ini
        if modo_mudou:
            o_modo_decide = True
        elif prov_mudou:
            o_modo_decide = False
        else:  # conta nova ou nada mudou: provider on-line gravado manda
            o_modo_decide = prov == ProviderBoleto.PYCOBRANCA
        if not o_modo_decide:
            self.modo_cobranca = (ModoCobranca.OFFLINE if prov == ProviderBoleto.PYCOBRANCA
                                  else ModoCobranca.ONLINE)
            self.provider = prov
        else:
            online = provider_online_do_banco(self.banco)
            if self.modo_cobranca == ModoCobranca.ONLINE and online:
                self.provider = online
            else:
                self.modo_cobranca = ModoCobranca.OFFLINE
                self.provider = ProviderBoleto.PYCOBRANCA
        if self.provider != ProviderBoleto.PYCOBRANCA and not self.tenant_id and self.imobiliaria_id:
            self.tenant_id = f'imob{self.imobiliaria_id}-{self.provider}'

    @property
    def banco_nome(self):
        """Retorna o nome completo do banco"""
        return self.get_banco_display() if self.banco else ''

    # ── Credenciais cifradas (Boleto-API) ──
    @property
    def credenciais(self) -> dict:
        """Credenciais de API do banco (decifradas). {} se não houver."""
        from core.crypto import decrypt_dict
        return decrypt_dict(self.credenciais_cifradas)

    @credenciais.setter
    def credenciais(self, value):
        from core.crypto import encrypt_dict
        self.credenciais_cifradas = encrypt_dict(value or {})

    @property
    def bapi_token(self) -> str:
        """Token bapi_ (decifrado). '' se não houver."""
        from core.crypto import decrypt_str
        return decrypt_str(self.bapi_token_cifrado)

    def set_bapi_token(self, token):
        """Grava o token bapi_ cifrado e registra o timestamp de criação."""
        from core.crypto import encrypt_str
        from django.utils import timezone
        self.bapi_token_cifrado = encrypt_str(token or '')
        self.bapi_token_criado_em = timezone.now() if token else None

    @property
    def evento_secret(self) -> str:
        """Segredo HMAC dos eventos (decifrado). '' se não houver."""
        from core.crypto import decrypt_str
        return decrypt_str(self.evento_secret_cifrado)

    def set_evento_secret(self, secret):
        """Grava o segredo HMAC dos eventos cifrado e o momento da inscrição."""
        from core.crypto import encrypt_str
        from django.utils import timezone
        self.evento_secret_cifrado = encrypt_str(secret or '')
        self.eventos_inscritos_em = timezone.now() if secret else None

    def get_config(self, chave, default=None):
        """Lê um parâmetro (sem segredo) de account_config."""
        return (self.account_config or {}).get(chave, default)

    def account_config_faltando(self):
        """
        Lista as chaves OBRIGATÓRIAS de account_config ausentes para o provider
        desta conta (validação branda para onboarding). [] para BRCobrança ou
        quando tudo presente. Não é enforced no clean().
        """
        schema = ACCOUNT_CONFIG_SCHEMA.get(self.provider, {})
        cfg = self.account_config or {}
        return [k for k in schema.get('obrigatorias', []) if not cfg.get(k)]

    def clean(self):
        """Valida compatibilidade banco↔provider."""
        super().clean()
        from django.core.exceptions import ValidationError
        permitidos = PROVIDERS_POR_BANCO.get(self.banco, {ProviderBoleto.PYCOBRANCA})
        if self.provider and self.provider not in permitidos:
            nomes = ', '.join(sorted(permitidos))
            raise ValidationError({
                'provider': (
                    f'Provedor "{self.get_provider_display()}" incompatível com o '
                    f'banco {self.get_banco_display()}. Permitidos: {nomes}.'
                )
            })


class TipoImovel(models.TextChoices):
    """Tipos de imóveis disponíveis"""
    LOTE = 'LOTE', 'Lote'
    TERRENO = 'TERRENO', 'Terreno'
    CASA = 'CASA', 'Casa'
    APARTAMENTO = 'APARTAMENTO', 'Apartamento'
    COMERCIAL = 'COMERCIAL', 'Comercial'


class Imovel(TimeStampedModel):
    """Modelo para representar o Imóvel (Lote, Terreno, Casa, etc)"""
    imobiliaria = models.ForeignKey(
        Imobiliaria,
        on_delete=models.PROTECT,
        related_name='imoveis',
        verbose_name='Imobiliária'
    )
    tipo = models.CharField(
        max_length=20,
        choices=TipoImovel.choices,
        default=TipoImovel.LOTE,
        verbose_name='Tipo de Imóvel'
    )
    identificacao = models.CharField(
        max_length=100,
        verbose_name='Identificação',
        help_text='Aparece em contratos, relatórios e notificações quando quadra e lote estão vazios; com eles preenchidos, aparece "Quadra A — Lote 13".'
    )
    loteamento = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Loteamento/Empreendimento',
    )
    # D36: quadra e lote como campos próprios (texto, para preservar '01',
    # '12-A', 'A1'). A identificação continua guardando a descrição original.
    quadra = models.CharField(
        max_length=30,
        blank=True,
        default='',
        verbose_name='Quadra',
    )
    lote = models.CharField(
        max_length=30,
        blank=True,
        default='',
        verbose_name='Lote',
    )
    # D36 (rev. 2): complemento do lote (desmembramento: "A", "B", "parte A").
    # Não confundir com o complemento do endereço (casa, apartamento, bloco).
    complemento_lote = models.CharField(
        max_length=30,
        blank=True,
        default='',
        verbose_name='Complemento do lote',
        help_text='Usado no desmembramento (A, B, parte A). Aparece junto do lote: Lote 09-A.'
    )
    # Chave de ordenação natural (quadra, lote, complemento do lote), mantida em save().
    ordem_lote = models.CharField(
        max_length=120,
        blank=True,
        default='',
        editable=False,
        verbose_name='Ordem do lote'
    )

    # Endereço estruturado
    cep = models.CharField(
        max_length=9,
        blank=True,
        verbose_name='CEP',
    )
    logradouro = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Logradouro'
    )
    numero = models.CharField(
        max_length=10,
        blank=True,
        verbose_name='Número'
    )
    complemento = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Complemento',
        help_text='Casa, bloco ou sala do endereço. Não entra na identificação do lote.'
    )
    bairro = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Bairro'
    )
    cidade = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Cidade'
    )
    estado = models.CharField(
        max_length=2,
        blank=True,
        verbose_name='UF',
        choices=[
            ('AC', 'Acre'), ('AL', 'Alagoas'), ('AP', 'Amapá'), ('AM', 'Amazonas'),
            ('BA', 'Bahia'), ('CE', 'Ceará'), ('DF', 'Distrito Federal'), ('ES', 'Espírito Santo'),
            ('GO', 'Goiás'), ('MA', 'Maranhão'), ('MT', 'Mato Grosso'), ('MS', 'Mato Grosso do Sul'),
            ('MG', 'Minas Gerais'), ('PA', 'Pará'), ('PB', 'Paraíba'), ('PR', 'Paraná'),
            ('PE', 'Pernambuco'), ('PI', 'Piauí'), ('RJ', 'Rio de Janeiro'), ('RN', 'Rio Grande do Norte'),
            ('RS', 'Rio Grande do Sul'), ('RO', 'Rondônia'), ('RR', 'Roraima'), ('SC', 'Santa Catarina'),
            ('SP', 'São Paulo'), ('SE', 'Sergipe'), ('TO', 'Tocantins'),
        ]
    )

    # Endereço completo (legacy/compatibilidade)
    endereco = models.TextField(
        blank=True,
        verbose_name='Endereço Completo',
        help_text='Campo legado - use os campos estruturados acima'
    )

    # Georreferenciamento
    latitude = models.DecimalField(
        max_digits=10,
        decimal_places=7,
        null=True,
        blank=True,
        verbose_name='Latitude',
    )
    longitude = models.DecimalField(
        max_digits=10,
        decimal_places=7,
        null=True,
        blank=True,
        verbose_name='Longitude',
    )

    # Dados do imóvel
    area = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name='Área (m²)',
    )
    valor = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='Valor (R$)',
    )

    # Documentação
    matricula = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Matrícula',
        help_text='Número da matrícula no Cartório de Registro de Imóveis.'
    )
    inscricao_municipal = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Inscrição Municipal',
        help_text='Número do imóvel no cadastro da prefeitura (o mesmo do carnê de IPTU).'
    )

    observacoes = models.TextField(blank=True, verbose_name='Observações')
    disponivel = models.BooleanField(
        default=True, verbose_name='Disponível para venda',
        help_text='Só imóveis disponíveis aparecem para novos contratos.'
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Imóvel'
        verbose_name_plural = 'Imóveis'
        ordering = ['loteamento', 'identificacao']
        indexes = [
            models.Index(fields=['disponivel', 'ativo']),
            models.Index(fields=['loteamento']),
            models.Index(fields=['imobiliaria', 'loteamento', 'ordem_lote'],
                         name='core_imovel_ordem_lote_idx'),
        ]

    TIPOS_COM_QUADRA_LOTE = (TipoImovel.LOTE, TipoImovel.TERRENO)

    def __str__(self):
        if self.loteamento:
            return f"{self.loteamento} - {self.descricao_lote}"
        return self.descricao_lote

    def save(self, *args, **kwargs):
        from core.quadra_lote import chave_ordem
        self.quadra = (self.quadra or '').strip()
        self.lote = (self.lote or '').strip()
        self.complemento_lote = (self.complemento_lote or '').strip()
        self.ordem_lote = chave_ordem(self.quadra, self.lote, self.complemento_lote)
        update_fields = kwargs.get('update_fields')
        if update_fields is not None and {'quadra', 'lote', 'complemento_lote'} & set(update_fields):
            kwargs['update_fields'] = set(update_fields) | {'ordem_lote'}
        super().save(*args, **kwargs)

    @property
    def lote_com_complemento(self):
        """Lote mais o complemento do lote: "09-A" (complemento curto, sem
        espaço) ou "09 parte A". Vazio sem lote nem complemento do lote."""
        lote, comp = self.lote, self.complemento_lote
        if lote and comp:
            return f'{lote}-{comp}' if ' ' not in comp else f'{lote} {comp}'
        return lote or comp

    @property
    def descricao_lote(self):
        """D36: identificação comercial do imóvel em contratos, relatórios, mapa
        e notificações. Com quadra/lote preenchidos: "Quadra C — Lote 09-A"
        (o complemento do lote entra junto do lote; o complemento do endereço,
        como "Casa 02", não entra); sem eles, a identificação original."""
        partes = []
        if self.quadra:
            partes.append(f'Quadra {self.quadra}')
        if self.lote:
            partes.append(f'Lote {self.lote_com_complemento}')
        if not partes:
            return self.identificacao
        return ' — '.join(partes)

    @classmethod
    def q_quadra_lote_a_revisar(cls):
        """Lotes/terrenos sem quadra ou sem lote preenchido (a migração não
        conseguiu extrair com segurança da identificação)."""
        return Q(tipo__in=cls.TIPOS_COM_QUADRA_LOTE) & (Q(quadra='') | Q(lote=''))

    @property
    def tem_coordenadas(self):
        """Verifica se o imóvel tem coordenadas de geolocalização"""
        return self.latitude is not None and self.longitude is not None

    @property
    def endereco_formatado(self):
        """Retorna o endereço formatado"""
        partes = []
        if self.logradouro:
            partes.append(self.logradouro)
        if self.numero:
            partes.append(self.numero)
        if self.complemento:
            partes.append(f"- {self.complemento}")
        if self.bairro:
            partes.append(f", {self.bairro}")
        if self.cidade:
            partes.append(f", {self.cidade}")
        if self.estado:
            partes.append(f"/{self.estado}")
        if self.cep:
            partes.append(f" - CEP: {self.cep}")
        return ' '.join(partes) if partes else self.endereco


class VerticePoligono(models.Model):
    """Vértice de polígono de lote — define o contorno georreferenciado do imóvel no mapa."""
    imovel = models.ForeignKey(
        Imovel,
        on_delete=models.CASCADE,
        related_name='vertices',
        verbose_name='Imóvel'
    )
    ordem = models.PositiveSmallIntegerField(verbose_name='Ordem')
    latitude = models.DecimalField(
        max_digits=10,
        decimal_places=7,
        verbose_name='Latitude'
    )
    longitude = models.DecimalField(
        max_digits=10,
        decimal_places=7,
        verbose_name='Longitude'
    )

    class Meta:
        verbose_name = 'Vértice de Polígono'
        verbose_name_plural = 'Vértices de Polígonos'
        ordering = ['imovel', 'ordem']
        unique_together = [['imovel', 'ordem']]

    def __str__(self):
        return f"{self.imovel} — V{self.ordem} ({self.latitude}, {self.longitude})"


def caminho_planta_overlay(instance, filename):
    """HU-22: novos uploads de planta ficam numa pasta da imobiliária
    (`loteamento/overlays/<id>/`). Arquivos antigos não são movidos."""
    pasta = instance.imobiliaria_id or 'sem-imobiliaria'
    return f'loteamento/overlays/{pasta}/{filename}'


class LoteamentoOverlay(TimeStampedModel):
    """Planta baixa (imagem) georreferenciada para exibir como overlay no mapa de um loteamento.
    Os 4 campos lat/lng_sw/ne definem o retângulo de sobreposição (SW = sudoeste, NE = nordeste).

    HU-22: a planta pertence a uma imobiliária (chave imobiliária + nome do
    loteamento) — duas imobiliárias podem ter loteamentos de mesmo nome. Planta
    sem imobiliária (legado de nome ambíguo) só aparece para staff/superuser.
    """
    imobiliaria = models.ForeignKey(
        'Imobiliaria',
        on_delete=models.CASCADE,
        related_name='overlays_loteamento',
        null=True,
        blank=True,
        verbose_name='Imobiliária',
        help_text='Imobiliária dona do loteamento. Sem imobiliária, a planta só aparece para administradores.',
    )
    nome_loteamento = models.CharField(
        max_length=200,
        verbose_name='Nome do Loteamento',
        help_text='Deve corresponder exatamente ao campo loteamento dos imóveis.',
        db_index=True,
    )
    imagem = models.ImageField(
        upload_to=caminho_planta_overlay,
        verbose_name='Planta Baixa',
        help_text='Imagem da planta baixa (PNG/JPG). Recomendado: fundo transparente (PNG).',
    )
    lat_sw = models.DecimalField(max_digits=10, decimal_places=7, verbose_name='Latitude SW')
    lng_sw = models.DecimalField(max_digits=10, decimal_places=7, verbose_name='Longitude SW')
    lat_ne = models.DecimalField(max_digits=10, decimal_places=7, verbose_name='Latitude NE')
    lng_ne = models.DecimalField(max_digits=10, decimal_places=7, verbose_name='Longitude NE')
    opacidade = models.FloatField(
        default=0.7,
        verbose_name='Opacidade (0–1)',
        help_text='0 = invisível, 1 = opaco. Padrão: 0.7',
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Overlay de Loteamento'
        verbose_name_plural = 'Overlays de Loteamento'
        ordering = ['nome_loteamento']
        indexes = [
            models.Index(fields=['imobiliaria', 'nome_loteamento'], name='core_overlay_imob_nome_idx'),
        ]

    def __str__(self):
        return f"Overlay — {self.nome_loteamento}"

    def bounds(self):
        return [[float(self.lat_sw), float(self.lng_sw)], [float(self.lat_ne), float(self.lng_ne)]]


class Comprador(TimeStampedModel):
    """Modelo para representar o Comprador do imóvel (Pessoa Física ou Jurídica)"""

    # Tipo de Pessoa
    TIPO_PESSOA_CHOICES = [
        ('PF', 'Pessoa Física'),
        ('PJ', 'Pessoa Jurídica'),
    ]
    tipo_pessoa = models.CharField(
        max_length=2,
        choices=TIPO_PESSOA_CHOICES,
        default='PF',
        verbose_name='Tipo de Pessoa'
    )

    # Dados Gerais (para ambos PF e PJ)
    nome = models.CharField(
        max_length=200,
        verbose_name='Nome Completo / Razão Social'
    )

    # Dados Pessoa Física
    cpf = models.CharField(
        max_length=14,
        blank=True,
        null=True,
        validators=[RegexValidator(
            regex=r'^\d{3}\.\d{3}\.\d{3}-\d{2}$',
            message='CPF deve estar no formato XXX.XXX.XXX-XX'
        )],
        verbose_name='CPF'
    )
    rg = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='RG'
    )
    data_nascimento = models.DateField(
        blank=True,
        null=True,
        verbose_name='Data de Nascimento'
    )
    estado_civil = models.CharField(
        max_length=50,
        blank=True,
        choices=[
            ('SOLTEIRO', 'Solteiro(a)'),
            ('CASADO', 'Casado(a)'),
            ('DIVORCIADO', 'Divorciado(a)'),
            ('VIUVO', 'Viúvo(a)'),
            ('UNIAO_ESTAVEL', 'União Estável'),
        ],
        verbose_name='Estado Civil'
    )
    profissao = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Profissão'
    )

    # Dados Pessoa Jurídica
    cnpj = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        verbose_name='CNPJ',
        help_text='Aceita também o CNPJ alfanumérico.'
    )
    nome_fantasia = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Nome Fantasia'
    )
    inscricao_estadual = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Inscrição Estadual'
    )
    inscricao_municipal = models.CharField(
        max_length=20,
        blank=True,
        verbose_name='Inscrição Municipal'
    )
    responsavel_legal = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Responsável Legal'
    )
    responsavel_cpf = models.CharField(
        max_length=14,
        blank=True,
        verbose_name='CPF do Responsável'
    )

    # Dados de Endereço (estruturado)
    cep = models.CharField(
        max_length=9,
        blank=True,
        verbose_name='CEP'
    )
    logradouro = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Logradouro'
    )
    numero = models.CharField(
        max_length=10,
        blank=True,
        verbose_name='Número'
    )
    complemento = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Complemento'
    )
    bairro = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Bairro'
    )
    cidade = models.CharField(
        max_length=100,
        blank=True,
        verbose_name='Cidade'
    )
    estado = models.CharField(
        max_length=2,
        blank=True,
        verbose_name='UF',
        choices=[
            ('AC', 'Acre'), ('AL', 'Alagoas'), ('AP', 'Amapá'), ('AM', 'Amazonas'),
            ('BA', 'Bahia'), ('CE', 'Ceará'), ('DF', 'Distrito Federal'), ('ES', 'Espírito Santo'),
            ('GO', 'Goiás'), ('MA', 'Maranhão'), ('MT', 'Mato Grosso'), ('MS', 'Mato Grosso do Sul'),
            ('MG', 'Minas Gerais'), ('PA', 'Pará'), ('PB', 'Paraíba'), ('PR', 'Paraná'),
            ('PE', 'Pernambuco'), ('PI', 'Piauí'), ('RJ', 'Rio de Janeiro'), ('RN', 'Rio Grande do Norte'),
            ('RS', 'Rio Grande do Sul'), ('RO', 'Rondônia'), ('RR', 'Roraima'), ('SC', 'Santa Catarina'),
            ('SP', 'São Paulo'), ('SE', 'Sergipe'), ('TO', 'Tocantins'),
        ]
    )

    # Dados de Contato (mantido para compatibilidade)
    endereco = models.TextField(
        blank=True,
        verbose_name='Endereço Completo (legacy)',
        help_text='Campo legado - use os campos separados acima'
    )
    telefone = models.CharField(max_length=20, blank=True, verbose_name='Telefone')
    celular = models.CharField(max_length=20, blank=True, verbose_name='Celular')
    email = models.EmailField(
        blank=True,
        validators=[EmailValidator()],
        verbose_name='E-mail',
        help_text='Usado para enviar as notificações ao comprador.'
    )

    # Preferências de Notificação
    notificar_email = models.BooleanField(
        default=True,
        verbose_name='Notificar por E-mail'
    )
    notificar_sms = models.BooleanField(
        default=False,
        verbose_name='Notificar por SMS'
    )
    notificar_whatsapp = models.BooleanField(
        default=False,
        verbose_name='Notificar por WhatsApp'
    )

    # Cônjuge (se casado ou união estável)
    conjuge_nome = models.CharField(
        max_length=200,
        blank=True,
        verbose_name='Nome do Cônjuge'
    )
    conjuge_cpf = models.CharField(
        max_length=14,
        blank=True,
        validators=[RegexValidator(
            regex=r'^\d{3}\.\d{3}\.\d{3}-\d{2}$',
            message='CPF deve estar no formato XXX.XXX.XXX-XX'
        )],
        verbose_name='CPF do Cônjuge'
    )
    conjuge_rg = models.CharField(max_length=20, blank=True, verbose_name='RG do Cônjuge')

    observacoes = models.TextField(blank=True, verbose_name='Observações')
    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    # Bloqueio de Crédito por Inadimplência (35.2)
    bloqueio_credito = models.BooleanField(
        default=False,
        verbose_name='Bloqueio de Crédito',
        help_text='Comprador está bloqueado por inadimplência'
    )
    bloqueio_credito_motivo = models.TextField(
        blank=True,
        verbose_name='Motivo do Bloqueio'
    )
    bloqueio_credito_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Bloqueado em'
    )

    # D17: vínculo cadastral direto com as imobiliárias (pode ser mais de uma).
    # Define quem enxerga o cadastro, junto com os contratos — ver
    # `compradores_visiveis`.
    imobiliarias = models.ManyToManyField(
        'Imobiliaria',
        through='CompradorImobiliaria',
        related_name='compradores_vinculados',
        blank=True,
        verbose_name='Imobiliárias vinculadas'
    )

    class Meta:
        verbose_name = 'Comprador'
        verbose_name_plural = 'Compradores'
        ordering = ['nome']
        indexes = [
            models.Index(fields=['tipo_pessoa']),
            models.Index(fields=['cpf']),
            models.Index(fields=['cnpj']),
            models.Index(fields=['bloqueio_credito']),
        ]

    def __str__(self):
        if self.tipo_pessoa == 'PF':
            return f"{self.nome} - CPF: {self.cpf}" if self.cpf else self.nome
        else:
            return f"{self.nome} - CNPJ: {self.cnpj}" if self.cnpj else self.nome

    def clean(self):
        """Validação customizada para garantir dados obrigatórios por tipo"""
        from django.core.exceptions import ValidationError

        if self.tipo_pessoa == 'PF':
            # Para Pessoa Física, CPF é obrigatório
            if not self.cpf:
                raise ValidationError({'cpf': 'CPF é obrigatório para Pessoa Física'})
        elif self.tipo_pessoa == 'PJ':
            # Para Pessoa Jurídica, CNPJ é obrigatório
            if not self.cnpj:
                raise ValidationError({'cnpj': 'CNPJ é obrigatório para Pessoa Jurídica'})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def documento(self):
        """Retorna o documento principal (CPF ou CNPJ)"""
        return self.cpf if self.tipo_pessoa == 'PF' else self.cnpj

    @property
    def nome_exibicao(self):
        """Retorna o nome de exibição apropriado"""
        if self.tipo_pessoa == 'PF':
            return self.nome
        else:
            return self.nome_fantasia if self.nome_fantasia else self.nome


class CompradorImobiliaria(models.Model):
    """D17: vínculo cadastral entre comprador e imobiliária.

    Criado no cadastro do comprador (imobiliárias do operador), ao criar um
    contrato (imobiliária do contrato) e, para a base existente, pela migração
    a partir dos contratos.
    """
    ORIGEM_CADASTRO = 'CADASTRO'
    ORIGEM_CONTRATO = 'CONTRATO'
    ORIGEM_MIGRACAO = 'MIGRACAO'
    ORIGEM_ADMIN = 'ADMIN'
    ORIGEM_CHOICES = [
        (ORIGEM_CADASTRO, 'Cadastro do comprador'),
        (ORIGEM_CONTRATO, 'Contrato'),
        (ORIGEM_MIGRACAO, 'Migração (contratos existentes)'),
        (ORIGEM_ADMIN, 'Administração'),
    ]

    comprador = models.ForeignKey(
        Comprador, on_delete=models.CASCADE,
        related_name='vinculos_imobiliaria', verbose_name='Comprador',
    )
    imobiliaria = models.ForeignKey(
        'Imobiliaria', on_delete=models.CASCADE,
        related_name='vinculos_comprador', verbose_name='Imobiliária',
    )
    origem = models.CharField(
        max_length=10, choices=ORIGEM_CHOICES, default=ORIGEM_ADMIN,
        verbose_name='Origem do vínculo',
    )
    criado_em = models.DateTimeField(auto_now_add=True, verbose_name='Vinculado em')

    class Meta:
        verbose_name = 'Vínculo comprador × imobiliária'
        verbose_name_plural = 'Vínculos comprador × imobiliária'
        constraints = [
            models.UniqueConstraint(fields=['comprador', 'imobiliaria'],
                                    name='uniq_comprador_imobiliaria'),
        ]

    def __str__(self):
        return f'{self.comprador_id} ↔ {self.imobiliaria_id}'


def vincular_comprador_imobiliaria(comprador, imobiliaria, origem=CompradorImobiliaria.ORIGEM_CADASTRO):
    """Garante o vínculo cadastral (idempotente). Retorna o vínculo."""
    vinculo, _ = CompradorImobiliaria.objects.get_or_create(
        comprador_id=getattr(comprador, 'pk', comprador),
        imobiliaria_id=getattr(imobiliaria, 'pk', imobiliaria),
        defaults={'origem': origem},
    )
    return vinculo


# =============================================================================
# CONTROLE DE ACESSO
# =============================================================================

class AcessoUsuario(TimeStampedModel):
    """
    Registro de acesso do usuário a uma imobiliária específica.

    Modelo flexível que permite:
    - Um usuário pode ter acesso a múltiplas contabilidades
    - Dentro de cada contabilidade, o usuário pode ter acesso a imobiliárias específicas

    Exemplo:
    - Usuário A → Contabilidade A → Imobiliária A
    - Usuário A → Contabilidade A → Imobiliária B
    - Usuário A → Contabilidade B → Imobiliária E
    """
    usuario = models.ForeignKey(
        'auth.User',
        on_delete=models.CASCADE,
        related_name='acessos',
        verbose_name='Usuário'
    )
    contabilidade = models.ForeignKey(
        'Contabilidade',
        on_delete=models.CASCADE,
        related_name='acessos_usuarios',
        verbose_name='Contabilidade'
    )
    imobiliaria = models.ForeignKey(
        'Imobiliaria',
        on_delete=models.CASCADE,
        related_name='acessos_usuarios',
        verbose_name='Imobiliária'
    )

    # Permissões específicas (opcional para granularidade futura)
    pode_editar = models.BooleanField(
        default=True,
        verbose_name='Pode Editar',
        help_text='Pode criar e editar registros.'
    )
    pode_excluir = models.BooleanField(
        default=False,
        verbose_name='Pode Excluir',
        help_text='Pode excluir registros.'
    )
    # D35 (HU-19): assumir, transferir e encerrar atendimentos do WhatsApp.
    pode_atender_whatsapp = models.BooleanField(
        default=False,
        verbose_name='Pode atender no WhatsApp',
        help_text='Pode assumir, transferir e encerrar atendimentos do WhatsApp desta imobiliária.'
    )

    ativo = models.BooleanField(default=True, verbose_name='Ativo')

    class Meta:
        verbose_name = 'Acesso de Usuário'
        verbose_name_plural = 'Acessos de Usuários'
        ordering = ['usuario__username', 'contabilidade__nome', 'imobiliaria__nome']
        unique_together = [['usuario', 'contabilidade', 'imobiliaria']]
        indexes = [
            models.Index(fields=['usuario', 'ativo']),
            models.Index(fields=['contabilidade', 'ativo']),
            models.Index(fields=['imobiliaria', 'ativo']),
        ]

    def __str__(self):
        return f"{self.usuario.username} → {self.contabilidade.nome} → {self.imobiliaria.nome}"

    def clean(self):
        """Valida imobiliária↔contabilidade e a exclusividade Comprador × Usuário."""
        from django.core.exceptions import ValidationError

        if self.imobiliaria_id and self.contabilidade_id:
            if self.imobiliaria.contabilidade_id != self.contabilidade_id:
                raise ValidationError({
                    'imobiliaria': 'A imobiliária deve pertencer à contabilidade selecionada'
                })
        # HU-28 RN-5: quem é comprador do portal não pode ser usuário interno.
        if self.usuario_id and hasattr(self.usuario, 'acesso_comprador'):
            raise ValidationError(
                'Este usuário é um comprador do portal e não pode receber acesso interno.')

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


class PerfilUsuario(TimeStampedModel):
    """
    Perfil estendido do usuário interno (HU-28).

    - `papel`: ADMIN (pode cadastrar/gerenciar usuários no próprio escopo) ou
      COMUM (só opera os módulos a que tem acesso).
    - `deve_trocar_senha`: quando o usuário foi criado com senha inicial pelo
      gestor, obriga a troca no primeiro acesso.

    Papel é independente das permissões por imobiliária (`AcessoUsuario`):
    `papel` diz *se administra usuários*; `pode_editar`/`pode_excluir` dizem
    *o que faz nos dados de cada imobiliária*.
    """
    PAPEL_ADMIN = 'ADMIN'
    PAPEL_COMUM = 'COMUM'
    PAPEL_CHOICES = [
        (PAPEL_ADMIN, 'Administrador'),
        (PAPEL_COMUM, 'Usuário comum'),
    ]

    usuario = models.OneToOneField(
        'auth.User', on_delete=models.CASCADE, related_name='perfil',
        verbose_name='Usuário')
    papel = models.CharField(
        max_length=6, choices=PAPEL_CHOICES, default=PAPEL_COMUM,
        verbose_name='Perfil de acesso')
    deve_trocar_senha = models.BooleanField(
        default=False, verbose_name='Deve trocar senha no próximo acesso')
    # UX23: preferências do menu por usuário (antes ficavam no navegador e
    # valiam para todos que usavam o mesmo computador)
    # P4 (4ª revisão): vazio = o usuário ainda não escolheu → vale o padrão do
    # sistema (settings.MENU_LATERAL_PADRAO, menu lateral).
    menu_lateral = models.BooleanField(
        null=True, blank=True, default=None, verbose_name='Usar menu lateral')
    menu_lateral_recolhido = models.BooleanField(
        default=False, verbose_name='Menu lateral recolhido')

    class Meta:
        verbose_name = 'Perfil de Usuário'
        verbose_name_plural = 'Perfis de Usuários'

    def __str__(self):
        return f'{self.usuario.get_username()} — {self.get_papel_display()}'

    @property
    def is_admin(self) -> bool:
        return self.papel == self.PAPEL_ADMIN


class FavoritoNavegacao(models.Model):
    """
    Favorito da navegação (busca/menu), por usuário.

    Guarda só um endereço interno do sistema e o título exibido. O acesso à
    tela continua sendo verificado pela própria tela: o favorito é um atalho.
    """
    TIPO_TELA = 'tela'
    TIPO_CONTRATO = 'contrato'
    TIPO_PARCELA = 'parcela'
    TIPO_CHOICES = [(TIPO_TELA, 'Tela'), (TIPO_CONTRATO, 'Contrato'), (TIPO_PARCELA, 'Parcela')]
    LIMITE = 12

    usuario = models.ForeignKey(
        'auth.User', on_delete=models.CASCADE, related_name='favoritos_navegacao',
        verbose_name='Usuário')
    url = models.CharField(max_length=500, verbose_name='Endereço')
    titulo = models.CharField(max_length=150, verbose_name='Título')
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, default=TIPO_TELA, verbose_name='Tipo')
    ordem = models.PositiveSmallIntegerField(default=0, verbose_name='Ordem')
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Favorito da navegação'
        verbose_name_plural = 'Favoritos da navegação'
        ordering = ['ordem', '-criado_em']
        constraints = [
            models.UniqueConstraint(fields=['usuario', 'url'], name='favorito_nav_usuario_url_unico'),
        ]

    def __str__(self):
        return f'{self.usuario.get_username()} — {self.titulo}'

    def como_dict(self) -> dict:
        return {'url': self.url, 'titulo': self.titulo, 'tipo': self.tipo}


class ConviteUsuario(models.Model):
    """
    Convite para o usuário definir a própria senha (HU-28.2, decisão D10).

    - Validade própria (`USER_INVITATION_TIMEOUT_HOURS`, padrão 72 h),
      independente da recuperação de senha do Django.
    - Uso único: depois de usado (`usado_em`) o link não vale mais.
    - Um novo envio invalida os convites anteriores ainda pendentes
      (`invalidado_em`).
    - O token nunca é gravado em claro: guarda-se só o SHA-256 dele.
    """
    SITUACAO_PENDENTE = 'PENDENTE'
    SITUACAO_USADO = 'USADO'
    SITUACAO_SUBSTITUIDO = 'SUBSTITUIDO'
    SITUACAO_EXPIRADO = 'EXPIRADO'

    usuario = models.ForeignKey(
        'auth.User', on_delete=models.CASCADE, related_name='convites',
        verbose_name='Usuário')
    token_hash = models.CharField(max_length=64, unique=True, verbose_name='Hash do token')
    criado_em = models.DateTimeField(auto_now_add=True, verbose_name='Enviado em')
    expira_em = models.DateTimeField(verbose_name='Expira em')
    usado_em = models.DateTimeField(null=True, blank=True, verbose_name='Usado em')
    invalidado_em = models.DateTimeField(null=True, blank=True, verbose_name='Invalidado em')
    enviado_por = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='+', verbose_name='Enviado por')

    class Meta:
        ordering = ['-criado_em']
        verbose_name = 'Convite de Usuário'
        verbose_name_plural = 'Convites de Usuários'
        indexes = [models.Index(fields=['usuario', 'criado_em'])]

    def __str__(self):
        return f'Convite de {self.usuario.get_username()} ({self.get_situacao_display()})'

    @staticmethod
    def hash_token(token: str) -> str:
        import hashlib
        return hashlib.sha256((token or '').encode('utf-8')).hexdigest()

    @staticmethod
    def validade():
        from datetime import timedelta
        from django.conf import settings
        return timedelta(hours=getattr(settings, 'USER_INVITATION_TIMEOUT_HOURS', 72))

    @classmethod
    def emitir(cls, usuario, enviado_por=None):
        """Invalida os convites pendentes do usuário e cria um novo.

        Retorna `(convite, token, invalidados)`; o token em claro só existe
        aqui, para montar o link do e-mail.
        """
        import secrets
        from django.db import transaction
        from django.utils import timezone
        agora = timezone.now()
        token = secrets.token_urlsafe(32)
        with transaction.atomic():
            pendentes = cls.objects.select_for_update().filter(
                usuario=usuario, usado_em__isnull=True, invalidado_em__isnull=True)
            invalidados = list(pendentes.values_list('pk', flat=True))
            pendentes.update(invalidado_em=agora)
            convite = cls.objects.create(
                usuario=usuario, token_hash=cls.hash_token(token),
                expira_em=agora + cls.validade(),
                enviado_por=enviado_por if getattr(enviado_por, 'pk', None) else None)
        return convite, token, invalidados

    @classmethod
    def localizar(cls, token):
        if not token:
            return None
        return cls.objects.select_related('usuario').filter(
            token_hash=cls.hash_token(token)).first()

    @property
    def situacao(self) -> str:
        from django.utils import timezone
        if self.usado_em:
            return self.SITUACAO_USADO
        if self.invalidado_em:
            return self.SITUACAO_SUBSTITUIDO
        if self.expira_em <= timezone.now():
            return self.SITUACAO_EXPIRADO
        return self.SITUACAO_PENDENTE

    def get_situacao_display(self) -> str:
        return {
            self.SITUACAO_PENDENTE: 'pendente',
            self.SITUACAO_USADO: 'usado',
            self.SITUACAO_SUBSTITUIDO: 'substituído por um novo envio',
            self.SITUACAO_EXPIRADO: 'expirado',
        }[self.situacao]

    @property
    def esta_valido(self) -> bool:
        return self.situacao == self.SITUACAO_PENDENTE and self.usuario.is_active


# =============================================================================
# FUNÇÕES DE ACESSO (helpers)
# =============================================================================

def usuario_tem_permissao_total(user):
    """
    Administração global irrestrita: só o superusuário (D30).

    Staff (`is_staff`) não é administrador global: entra no Django admin
    conforme as permissões Django concedidas e, no resto do sistema, o escopo
    de dados vem dos seus `AcessoUsuario`, como qualquer usuário.
    """
    if not getattr(user, 'is_authenticated', False):
        return False
    return bool(user.is_superuser)


def pode_gerenciar_usuarios(user) -> bool:
    """
    HU-28 RN-1: só administradores cadastram/gerenciam usuários — perfil ADMIN
    ou administração global (superusuário — D30; staff sozinho não basta). O
    escopo do que ele concede continua limitado às suas próprias
    contabilidades/imobiliárias (RN-2).
    """
    if not getattr(user, 'is_authenticated', False):
        return False
    if usuario_tem_permissao_total(user):
        return True
    perfil = getattr(user, 'perfil', None)
    return bool(perfil and perfil.papel == PerfilUsuario.PAPEL_ADMIN)


def usuario_deve_trocar_senha(user) -> bool:
    """True se o usuário tem perfil com o flag de troca obrigatória ligado."""
    perfil = getattr(user, 'perfil', None)
    return bool(perfil and perfil.deve_trocar_senha)


def get_contabilidades_usuario(user):
    """Retorna as contabilidades que o usuário pode acessar"""
    if not user.is_authenticated:
        return Contabilidade.objects.none()

    # Superusuário tem acesso total (staff não — D30)
    if usuario_tem_permissao_total(user):
        return Contabilidade.objects.filter(ativo=True)

    return Contabilidade.objects.filter(
        acessos_usuarios__usuario=user,
        acessos_usuarios__ativo=True,
        ativo=True
    ).distinct()


def get_imobiliarias_usuario(user, contabilidade=None):
    """
    Retorna as imobiliárias que o usuário pode acessar.
    Opcionalmente filtra por contabilidade.
    """
    if not user.is_authenticated:
        return Imobiliaria.objects.none()

    # Superusuário tem acesso total (staff não — D30)
    if usuario_tem_permissao_total(user):
        qs = Imobiliaria.objects.filter(ativo=True)
        if contabilidade:
            qs = qs.filter(contabilidade=contabilidade)
        return qs

    qs = Imobiliaria.objects.filter(
        acessos_usuarios__usuario=user,
        acessos_usuarios__ativo=True,
        ativo=True
    )
    if contabilidade:
        qs = qs.filter(contabilidade=contabilidade)

    return qs.distinct()


def get_imobiliarias_editaveis(user):
    """Imobiliárias ativas em que o usuário pode criar/editar (AcessoUsuario
    ativo com pode_editar). Superusuário: todas as ativas (D30)."""
    if not getattr(user, 'is_authenticated', False):
        return Imobiliaria.objects.none()
    if usuario_tem_permissao_total(user):
        return Imobiliaria.objects.filter(ativo=True)
    return Imobiliaria.objects.filter(
        acessos_usuarios__usuario=user,
        acessos_usuarios__ativo=True,
        acessos_usuarios__pode_editar=True,
        ativo=True,
    ).distinct()


def compradores_visiveis(user, queryset=None):
    """D17: escopo único de visualização de compradores.

    Superusuário vê todos (staff não — D30). Os demais veem o comprador que
    tem vínculo cadastral com alguma imobiliária do usuário OU contrato numa
    imobiliária do usuário. Comprador sem vínculo e sem contrato só aparece
    para o superusuário. `queryset` (opcional) é restringido, não substituído.
    """
    qs = Comprador.objects.all() if queryset is None else queryset
    if user is None or not getattr(user, 'is_authenticated', False):
        return qs.none()
    if usuario_tem_permissao_total(user):
        return qs
    imob_ids = list(get_imobiliarias_usuario(user).values_list('id', flat=True))
    return _compradores_das_imobiliarias(qs, imob_ids)


def _compradores_das_imobiliarias(qs, imob_ids):
    if not imob_ids:
        return qs.none()
    ids = Comprador.objects.filter(
        Q(vinculos_imobiliaria__imobiliaria_id__in=imob_ids)
        | Q(contratos__imobiliaria_id__in=imob_ids)
    ).values('pk')
    return qs.filter(pk__in=ids)


def compradores_alteraveis(user, queryset=None, acao='editar'):
    """Grupo C: compradores que o usuário pode alterar (acao='editar') ou
    desativar (acao='excluir') — os do escopo D17 calculado só com as
    imobiliárias em que ele tem `pode_editar` / `pode_excluir`."""
    qs = Comprador.objects.all() if queryset is None else queryset
    if user is None or not getattr(user, 'is_authenticated', False):
        return qs.none()
    if usuario_tem_permissao_total(user):
        return qs
    flag = 'pode_excluir' if acao == 'excluir' else 'pode_editar'
    imob_ids = list(AcessoUsuario.objects.filter(
        usuario=user, ativo=True, imobiliaria__ativo=True, **{flag: True},
    ).values_list('imobiliaria_id', flat=True))
    return _compradores_das_imobiliarias(qs, imob_ids)


def overlays_visiveis(user, queryset=None):
    """HU-22: plantas de loteamento (LoteamentoOverlay) no escopo do usuário.

    Staff/superuser veem todas, inclusive as sem imobiliária. Os demais só as
    das imobiliárias a que têm acesso. `queryset` (opcional) é restringido.
    """
    qs = LoteamentoOverlay.objects.all() if queryset is None else queryset
    if user is None or not getattr(user, 'is_authenticated', False):
        return qs.none()
    if usuario_tem_permissao_total(user):
        return qs
    return qs.filter(imobiliaria__in=get_imobiliarias_usuario(user))


def usuario_pode_ver_comprador(user, comprador) -> bool:
    """D17: True se o comprador está no escopo de `compradores_visiveis`."""
    pk = getattr(comprador, 'pk', comprador)
    return compradores_visiveis(user).filter(pk=pk).exists()


def usuarios_elegiveis_para_acesso(gestor, incluir_desativados=False):
    """Usuários que podem aparecer na tela de acessos para `gestor` (D12).

    - Compradores do portal: nunca.
    - Desativados: não, salvo `incluir_desativados`.
    - Administração global (`usuario_tem_permissao_total`): todos os usuários
      internos, inclusive superusuários.
    - Demais gestores: só usuários com acesso ativo a uma imobiliária do
      próprio escopo, e nunca usuários privilegiados (superusuário ou staff —
      D30). Convite pendente aparece (é identificado na tela por
      `has_usable_password`).
    """
    from django.contrib.auth import get_user_model
    qs = get_user_model().objects.filter(acesso_comprador__isnull=True)
    if not incluir_desativados:
        qs = qs.filter(is_active=True)
    if gestor is None or not getattr(gestor, 'is_authenticated', False):
        return qs.none()
    if usuario_tem_permissao_total(gestor):
        return qs
    imob_ids = list(get_imobiliarias_usuario(gestor).values_list('id', flat=True))
    return qs.filter(is_superuser=False, is_staff=False, acessos__imobiliaria_id__in=imob_ids,
                     acessos__ativo=True).distinct()


def usuario_tem_acesso_imobiliaria(user, imobiliaria):
    """Verifica se o usuário tem acesso a uma imobiliária específica"""
    if not user.is_authenticated:
        return False

    # Superusuário tem acesso total (staff não — D30)
    if usuario_tem_permissao_total(user):
        return True

    return AcessoUsuario.objects.filter(
        usuario=user,
        imobiliaria=imobiliaria,
        ativo=True
    ).exists()


def usuario_tem_acesso_contabilidade(user, contabilidade):
    """Verifica se o usuário tem acesso a uma contabilidade específica"""
    if not user.is_authenticated:
        return False

    # Superusuário tem acesso total (staff não — D30)
    if usuario_tem_permissao_total(user):
        return True

    return AcessoUsuario.objects.filter(
        usuario=user,
        contabilidade=contabilidade,
        ativo=True
    ).exists()


# =============================================================================
# HELPERS DE PAPEL / ROLE — Section 6 P3
# =============================================================================

def usuario_pode_editar(user, imobiliaria):
    """
    Verifica se o usuário pode criar/editar registros na imobiliária.
    Superusuário sempre pode (D30). Demais precisam de AcessoUsuario com pode_editar=True.
    """
    if not user.is_authenticated:
        return False
    if usuario_tem_permissao_total(user):
        return True
    return AcessoUsuario.objects.filter(
        usuario=user,
        imobiliaria=imobiliaria,
        ativo=True,
        pode_editar=True,
    ).exists()


def usuario_pode_excluir(user, imobiliaria):
    """
    Verifica se o usuário pode excluir registros na imobiliária.
    Superusuário sempre pode (D30). Demais precisam de AcessoUsuario com pode_excluir=True.
    """
    if not user.is_authenticated:
        return False
    if usuario_tem_permissao_total(user):
        return True
    return AcessoUsuario.objects.filter(
        usuario=user,
        imobiliaria=imobiliaria,
        ativo=True,
        pode_excluir=True,
    ).exists()


def usuario_eh_apenas_leitura(user, imobiliaria):
    """
    Verifica se o usuário é somente-leitura para a imobiliária
    (tem acesso mas pode_editar=False e pode_excluir=False).
    Perfil: Operador de Relatórios / Visualizador.
    """
    if not user.is_authenticated:
        return False
    if usuario_tem_permissao_total(user):
        return False  # admin sempre tem permissão total
    return AcessoUsuario.objects.filter(
        usuario=user,
        imobiliaria=imobiliaria,
        ativo=True,
        pode_editar=False,
        pode_excluir=False,
    ).exists()


def get_acesso_usuario(user, imobiliaria):
    """
    Retorna o registro AcessoUsuario para (user, imobiliaria) ou None.
    Útil para verificar permissões granulares.
    """
    if not user.is_authenticated:
        return None
    try:
        return AcessoUsuario.objects.get(
            usuario=user,
            imobiliaria=imobiliaria,
            ativo=True,
        )
    except AcessoUsuario.DoesNotExist:
        return None


# =============================================================================
# Parâmetros do Sistema
# =============================================================================

class ParametroSistema(models.Model):
    """
    Parâmetro global da plataforma. Nome (chave), descrição, domínio (tipo e
    opções) e grupo são definidos pelo sistema (``sync_params_from_env``); pela
    tela o usuário só altera o valor, validado pelo domínio em ``definir_valor``.
    Senhas e tokens ficam cifrados no banco e nunca voltam à tela.
    """
    TIPO_STR = 'str'
    TIPO_TEXTO = 'texto'
    TIPO_INT = 'int'
    TIPO_BOOL = 'bool'
    TIPO_LISTA = 'lista'
    TIPO_SECRET = 'secret'
    TIPO_CHOICES = [
        (TIPO_STR, 'Texto'),
        (TIPO_TEXTO, 'Texto longo'),
        (TIPO_INT, 'Número'),
        (TIPO_BOOL, 'Sim / Não'),
        (TIPO_LISTA, 'Lista'),
        (TIPO_SECRET, 'Senha / Token'),
    ]
    # Prefixo dos tokens Fernet: identifica um segredo já cifrado.
    _PREFIXO_CIFRADO = 'gAAAAA'

    GRUPO_EMAIL = 'email'
    GRUPO_TWILIO = 'twilio'
    GRUPO_IMAP = 'imap'
    GRUPO_TESTE = 'teste'
    GRUPO_NOTIFICACAO = 'notificacao'
    GRUPO_TAREFA = 'tarefa'
    GRUPO_PYCOBRANCA = 'pycobranca'
    GRUPO_PORTAL = 'portal'
    GRUPO_APLICACAO = 'aplicacao'
    GRUPO_BCB = 'bcb'
    GRUPO_SEGURANCA = 'seguranca'
    GRUPO_CHATBOT_IA = 'chatbot_ia'
    GRUPO_CHOICES = [
        (GRUPO_EMAIL, 'E-mail SMTP'),
        (GRUPO_TWILIO, 'Twilio (SMS / WhatsApp)'),
        (GRUPO_IMAP, 'Bounce / IMAP'),
        (GRUPO_TESTE, 'Modo de Teste'),
        (GRUPO_NOTIFICACAO, 'Notificações'),
        (GRUPO_TAREFA, 'Tarefas Agendadas'),
        (GRUPO_PYCOBRANCA, 'pyCobrança (motor offline)'),
        (GRUPO_PORTAL, 'Portal do Comprador'),
        (GRUPO_APLICACAO, 'Aplicação'),
        (GRUPO_BCB, 'APIs BCB'),
        (GRUPO_SEGURANCA, 'Segurança'),
        (GRUPO_CHATBOT_IA, 'Inteligência artificial'),
    ]

    chave = models.CharField(max_length=100, unique=True, verbose_name='Nome')
    valor = models.TextField(blank=True, default='', verbose_name='Valor')
    tipo = models.CharField(
        max_length=10, choices=TIPO_CHOICES, default=TIPO_STR, verbose_name='Domínio'
    )
    opcoes = models.JSONField(
        default=list, blank=True, verbose_name='Opções',
        help_text='Domínio Lista: pares [valor, rótulo] aceitos.',
    )
    grupo = models.CharField(
        max_length=20, choices=GRUPO_CHOICES, default=GRUPO_APLICACAO, verbose_name='Grupo'
    )
    descricao = models.CharField(max_length=300, blank=True, verbose_name='Descrição')
    atualizado_em = models.DateTimeField(auto_now=True, verbose_name='Atualizado em')
    modificado_manualmente = models.BooleanField(
        default=False,
        verbose_name='Alterado manualmente',
        help_text='Marcado automaticamente ao salvar pelo admin. '
                  'Protege o valor de ser sobrescrito pelo sync do .env.',
    )

    class Meta:
        ordering = ['grupo', 'chave']
        verbose_name = 'Parâmetro do Sistema'
        verbose_name_plural = 'Parâmetros do Sistema'

    def __str__(self):
        return f'{self.chave} = {self.valor_exibicao}'

    @property
    def valor_exibicao(self):
        if self.tipo == self.TIPO_SECRET and self.valor:
            return '••••••••'
        if self.tipo == self.TIPO_LISTA:
            return dict(self.opcoes_validas()).get(self.valor, self.valor)
        return self.valor

    @property
    def nome_quebravel(self):
        """Nome com ponto de quebra depois de cada sublinhado (nomes longos na tabela)."""
        from django.utils.html import escape
        from django.utils.safestring import mark_safe
        return mark_safe(escape(self.chave).replace('_', '_<wbr>'))

    @property
    def definido(self):
        """Há valor gravado (para segredos, a tela mostra só isto)."""
        return bool(self.valor)

    def opcoes_validas(self):
        """Pares (valor, rótulo) do domínio Lista; ignora entradas malformadas."""
        pares = []
        for item in self.opcoes or []:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                pares.append((str(item[0]), str(item[1])))
        return pares

    def _segredo_em_claro(self):
        valor = self.valor or ''
        if valor.startswith(self._PREFIXO_CIFRADO):
            from core.crypto import decrypt_str
            return decrypt_str(valor)
        return valor  # legado gravado antes do cifrado: cifrado no próximo save()

    def save(self, *args, **kwargs):
        if self.tipo == self.TIPO_SECRET and self.valor and not self.valor.startswith(self._PREFIXO_CIFRADO):
            from core.crypto import encrypt_str
            self.valor = encrypt_str(self.valor)
        super().save(*args, **kwargs)

    def definir_valor(self, texto, apagar=False):
        """
        Valida ``texto`` pelo domínio e o grava em ``valor`` (sem salvar).
        Segredo vazio sem ``apagar`` é recusado: a tela nunca mostra o valor
        atual, então campo vazio não pode significar "apagar".
        """
        from django.core.exceptions import ValidationError
        texto = '' if texto is None else str(texto)
        if self.tipo == self.TIPO_SECRET:
            if apagar:
                self.valor = ''
                return
            if not texto.strip():
                raise ValidationError('Digite o novo valor ou use "Apagar".')
            self.valor = texto.strip()
            return
        if self.tipo == self.TIPO_INT:
            try:
                self.valor = str(int(texto.strip()))
            except ValueError:
                raise ValidationError('Informe um número inteiro.')
            return
        if self.tipo == self.TIPO_BOOL:
            normal = texto.strip().lower()
            if normal not in ('true', 'false', '1', '0', 'sim', 'não', 'nao'):
                raise ValidationError('Escolha Sim ou Não.')
            self.valor = 'True' if normal in ('true', '1', 'sim') else 'False'
            return
        if self.tipo == self.TIPO_LISTA:
            if texto not in dict(self.opcoes_validas()):
                raise ValidationError('Escolha uma das opções da lista.')
            self.valor = texto
            return
        self.valor = texto.strip() if self.tipo == self.TIPO_STR else texto

    def get_valor_tipado(self):
        if self.tipo == self.TIPO_SECRET:
            return self._segredo_em_claro()
        if self.tipo == self.TIPO_INT:
            try:
                return int(self.valor)
            except (ValueError, TypeError):
                return 0
        if self.tipo == self.TIPO_BOOL:
            return self.valor.strip().lower() in ('true', '1', 'yes', 'on')
        return self.valor


class AcessoNegado(models.Model):
    """
    D-02: Registra tentativas de acesso negado (403/404 em rotas protegidas).
    Usado pelo AntiEnumeracaoMiddleware para detectar varredura de IDs.
    """
    ip = models.GenericIPAddressField(verbose_name='IP')
    usuario = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        verbose_name='Usuário'
    )
    url = models.CharField(max_length=500, verbose_name='URL')
    status_code = models.PositiveSmallIntegerField(verbose_name='Status HTTP')
    timestamp = models.DateTimeField(auto_now_add=True, verbose_name='Data/Hora')

    class Meta:
        ordering = ['-timestamp']
        verbose_name = 'Acesso Negado'
        verbose_name_plural = 'Acessos Negados'
        indexes = [
            models.Index(fields=['ip', 'timestamp']),
            models.Index(fields=['timestamp']),
        ]

    def __str__(self):
        return f'{self.ip} → {self.url} ({self.status_code}) em {self.timestamp:%d/%m/%Y %H:%M}'


# =============================================================================
# LOG DE AUDITORIA (35.1)
# =============================================================================

class LogAuditoria(models.Model):
    """Registra eventos críticos do sistema para fins de auditoria."""

    ACOES = [
        ('PAGAMENTO',           'Pagamento registrado'),
        ('BOLETO_GERADO',       'Boleto gerado'),
        ('REAJUSTE_APLICADO',   'Reajuste aplicado'),
        ('REAJUSTE_DESFEITO',   'Reajuste desfeito'),
        ('CNAB_RETORNO',        'CNAB retorno processado'),
        ('REMESSA_ENVIADA',     'Arquivo marcado como enviado ao banco'),
        ('IMPORTACAO_IA',      'Importação via IA'),
        ('EXPORTACAO',          'Exportação de relatório'),
        ('BLOQUEIO_CREDITO',    'Bloqueio de crédito ativado'),
        ('DESBLOQUEIO_CREDITO', 'Bloqueio de crédito removido'),
        ('VINCULO_PORTAL_APROVADO', 'Vínculo de cadastro no portal aprovado'),
        ('VINCULO_PORTAL_RECUSADO', 'Vínculo de cadastro no portal recusado'),
        ('VINCULO_PORTAL_REVOGADO', 'Vínculo de cadastro no portal revogado'),
        ('VINCULO_PORTAL_SOLICITADO', 'Vínculo de cadastro no portal solicitado'),
        ('VINCULO_PORTAL_CODIGO_ENVIADO', 'Código de vínculo enviado'),
        ('VINCULO_PORTAL_CODIGO_NAO_ENVIADO', 'Código de vínculo não enviado'),
        ('VINCULO_PORTAL_CONFIRMADO', 'Vínculo de cadastro confirmado por código'),
        ('VINCULO_PORTAL_CANCELADO', 'Vínculo de cadastro encerrado pelo comprador'),
        ('VINCULO_PORTAL_EXPIRADO', 'Pedido de vínculo expirado'),
        ('USUARIO_CRIADO',      'Usuário criado'),
        ('USUARIO_DESATIVADO',  'Usuário desativado'),
        ('USUARIO_REATIVADO',   'Usuário reativado'),
        ('ACESSO_CONCEDIDO',    'Acesso concedido'),
        ('ACESSO_ALTERADO',     'Permissões de acesso alteradas'),
        ('ACESSO_REVOGADO',     'Acesso revogado'),
        ('CONVITE_ENVIADO',     'Convite enviado'),
        ('CONVITE_REENVIADO',   'Convite reenviado'),
        ('ACESSO_NEGADO_ESCOPO', 'Acesso negado (fora do escopo)'),
        ('LINK_PUBLICO_RENOVADO', 'Novo link de boleto gerado'),
    ]

    usuario = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        verbose_name='Usuário'
    )
    acao = models.CharField(max_length=50, choices=ACOES, verbose_name='Ação')
    entidade = models.CharField(max_length=50, blank=True, verbose_name='Entidade')
    entidade_pk = models.PositiveIntegerField(null=True, blank=True, verbose_name='PK da Entidade')
    descricao = models.TextField(blank=True, verbose_name='Descrição')
    # D11: alteração estruturada — {acao, usuario_id, imobiliaria_id, antes,
    # depois, responsavel_id}. Nunca contém senha, token ou credencial
    # (ver `sanitizar_dados_auditoria`).
    dados = models.JSONField(null=True, blank=True, verbose_name='Alterações (antes/depois)')
    ip_address = models.GenericIPAddressField(null=True, blank=True, verbose_name='IP')
    timestamp = models.DateTimeField(auto_now_add=True, verbose_name='Data/Hora')

    class Meta:
        ordering = ['-timestamp']
        verbose_name = 'Log de Auditoria'
        verbose_name_plural = 'Logs de Auditoria'
        indexes = [
            models.Index(fields=['usuario', 'timestamp']),
            models.Index(fields=['entidade', 'entidade_pk']),
            models.Index(fields=['acao', 'timestamp']),
        ]

    def __str__(self):
        usuario_str = self.usuario.username if self.usuario else 'Sistema'
        return f'{self.timestamp:%d/%m/%Y %H:%M} — {self.get_acao_display()} por {usuario_str}'

    @property
    def dados_formatados(self) -> str:
        import json
        if not self.dados:
            return ''
        return json.dumps(self.dados, ensure_ascii=False, indent=2, sort_keys=False)


# Chaves que nunca vão para a auditoria (D11): senha, token, credencial…
_CHAVES_SENSIVEIS_AUDITORIA = ('senha', 'password', 'token', 'credencial', 'credential',
                               'secret', 'segredo', 'hash', 'chave', 'api_key', 'apikey')


def sanitizar_dados_auditoria(valor):
    """Remove recursivamente chaves sensíveis e converte para tipos JSON."""
    from datetime import date, datetime
    from decimal import Decimal as _Dec
    if isinstance(valor, dict):
        limpo = {}
        for k, v in valor.items():
            chave = str(k)
            if any(s in chave.lower() for s in _CHAVES_SENSIVEIS_AUDITORIA):
                continue
            limpo[chave] = sanitizar_dados_auditoria(v)
        return limpo
    if isinstance(valor, (list, tuple, set)):
        return [sanitizar_dados_auditoria(v) for v in valor]
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, _Dec):
        return str(valor)
    if valor is None or isinstance(valor, (bool, int, float, str)):
        return valor
    return str(valor)


def registrar_auditoria(request_or_user, acao, entidade='', entidade_pk=None, descricao='',
                        dados=None, estrito=False):
    """Registra evento de auditoria. Falha silenciosa para não interromper a operação.

    `dados` (D11) é o registro estruturado da alteração — normalmente
    `{'usuario_id', 'imobiliaria_id', 'antes', 'depois'}`. `acao` e
    `responsavel_id` são preenchidos aqui; chaves sensíveis são descartadas.

    `estrito=True` propaga a falha: usado quando o registro é gravado na mesma
    transação da mudança de estado, que então é desfeita junto (sem mudança
    sem registro).
    """
    try:
        usuario = None
        ip = None
        if hasattr(request_or_user, 'user'):  # é um request
            req = request_or_user
            u = req.user
            usuario = u if u.is_authenticated else None
            from core.utils.rede import ip_do_cliente
            ip = ip_do_cliente(req)
        elif hasattr(request_or_user, 'pk'):  # é um User
            usuario = request_or_user
        if dados is not None:
            dados = {'acao': acao, **sanitizar_dados_auditoria(dict(dados)),
                     'responsavel_id': getattr(usuario, 'pk', None)}
        LogAuditoria.objects.create(
            usuario=usuario, acao=acao, entidade=entidade,
            entidade_pk=entidade_pk, descricao=descricao, ip_address=ip or None,
            dados=dados,
        )
    except Exception:
        if estrito:
            raise


# ─── Monitor de Uso de IA ──────────────────────────────────────────────────────

class RegistroUsoIA(models.Model):
    """Registra cada chamada a APIs de IA com tokens consumidos e custo estimado."""

    PROVIDER_ANTHROPIC = 'ANTHROPIC'
    PROVIDER_GOOGLE    = 'GOOGLE'
    PROVIDER_CHOICES   = [
        (PROVIDER_ANTHROPIC, 'Anthropic Claude'),
        (PROVIDER_GOOGLE,    'Google Gemini'),
    ]

    OP_IMPORTACAO_PDF   = 'IMPORTACAO_PDF'
    OP_CHATBOT_INTENT   = 'CHATBOT_INTENT'
    OP_CHATBOT_HUMANIZE = 'CHATBOT_HUMANIZE'
    OP_CHOICES = [
        (OP_IMPORTACAO_PDF,   'Importação de Contrato PDF'),
        (OP_CHATBOT_INTENT,   'Chatbot — Classificação de Intent'),
        (OP_CHATBOT_HUMANIZE, 'Chatbot — Humanização de Resposta'),
    ]

    provider   = models.CharField(max_length=20, choices=PROVIDER_CHOICES, verbose_name='Provedor')
    modelo     = models.CharField(max_length=60, verbose_name='Modelo')
    operacao   = models.CharField(max_length=30, choices=OP_CHOICES, verbose_name='Operação')
    tokens_input  = models.PositiveIntegerField(default=0, verbose_name='Tokens entrada')
    tokens_output = models.PositiveIntegerField(default=0, verbose_name='Tokens saída')
    custo_usd  = models.DecimalField(max_digits=10, decimal_places=6, default=0, verbose_name='Custo (USD)')
    usuario    = models.ForeignKey(
        'auth.User', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='registros_uso_ia', verbose_name='Usuário',
    )
    contrato_importacao = models.ForeignKey(
        'contratos.ContratoImportacao', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='registros_uso_ia', verbose_name='Importação',
    )
    criado_em  = models.DateTimeField(auto_now_add=True, verbose_name='Data/Hora')

    class Meta:
        ordering = ['-criado_em']
        verbose_name = 'Registro de Uso de IA'
        verbose_name_plural = 'Registros de Uso de IA'
        indexes = [
            models.Index(fields=['criado_em']),
            models.Index(fields=['operacao', 'criado_em']),
            models.Index(fields=['usuario', 'criado_em']),
        ]

    def __str__(self):
        return f'{self.modelo} | {self.get_operacao_display()} | ${self.custo_usd:.4f}'


class LimiteUsoIA(models.Model):
    """Limite de uso das APIs de IA — por modelo ou por operação, com período configurável."""

    ESCOPO_MODELO   = 'MODELO'
    ESCOPO_OPERACAO = 'OPERACAO'
    TIPO_TOKENS = 'TOKENS'
    TIPO_REAIS  = 'REAIS'

    PERIODO_DIARIO     = 'DIARIO'
    PERIODO_SEMANAL    = 'SEMANAL'
    PERIODO_QUINZENAL  = 'QUINZENAL'
    PERIODO_MENSAL     = 'MENSAL'
    PERIODO_BIMESTRAL  = 'BIMESTRAL'
    PERIODO_SEMESTRAL  = 'SEMESTRAL'
    PERIODO_ANUAL      = 'ANUAL'

    ESCOPO_CHOICES = [
        (ESCOPO_MODELO,   'Modelo de IA'),
        (ESCOPO_OPERACAO, 'Operação'),
    ]
    TIPO_CHOICES = [
        (TIPO_TOKENS, 'Tokens'),
        (TIPO_REAIS,  'R$ (Reais)'),
    ]
    PERIODO_CHOICES = [
        (PERIODO_DIARIO,    'Diário'),
        (PERIODO_SEMANAL,   'Semanal'),
        (PERIODO_QUINZENAL, 'Quinzenal (15 dias)'),
        (PERIODO_MENSAL,    'Mensal'),
        (PERIODO_BIMESTRAL, 'Bimestral (2 meses)'),
        (PERIODO_SEMESTRAL, 'Semestral (6 meses)'),
        (PERIODO_ANUAL,     'Anual'),
    ]

    tipo_escopo  = models.CharField(max_length=10, choices=ESCOPO_CHOICES, verbose_name='Escopo')
    escopo_valor = models.CharField(max_length=60, verbose_name='Modelo / Operação')
    tipo_limite  = models.CharField(max_length=10, choices=TIPO_CHOICES, verbose_name='Tipo de limite')
    periodo      = models.CharField(
        max_length=12, choices=PERIODO_CHOICES, default=PERIODO_MENSAL, verbose_name='Período de reset',
    )
    valor_limite = models.DecimalField(max_digits=14, decimal_places=2, verbose_name='Limite')
    ativo        = models.BooleanField(default=True, verbose_name='Ativo')
    criado_em    = models.DateTimeField(auto_now_add=True)
    modificado_em = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('tipo_escopo', 'escopo_valor', 'tipo_limite', 'periodo')]
        ordering = ['tipo_escopo', 'escopo_valor', 'periodo']
        verbose_name = 'Limite de Uso de IA'
        verbose_name_plural = 'Limites de Uso de IA'

    def __str__(self):
        return (
            f'{self.get_tipo_escopo_display()} {self.escopo_valor} — '
            f'{self.valor_limite} {self.tipo_limite}/{self.get_periodo_display()}'
        )


# =============================================================================
# WORKFLOW DE IA (CASCADE DE MODELOS)
# =============================================================================

class WorkflowIA(TimeStampedModel):
    """Configuração nomeada de cascade de modelos de IA. Apenas um pode estar ativo."""

    nome = models.CharField(max_length=100, verbose_name='Nome do Workflow')
    descricao = models.TextField(blank=True, verbose_name='Descrição')
    ativo = models.BooleanField(
        default=False,
        verbose_name='Ativo',
        help_text='Apenas um workflow pode estar ativo. Se nenhum, usa a cascade padrão.',
    )

    class Meta:
        verbose_name = 'Workflow de IA'
        verbose_name_plural = 'Workflows de IA'
        ordering = ['-ativo', 'nome']

    def __str__(self):
        return f'{self.nome} [ATIVO]' if self.ativo else self.nome

    def ativar(self):
        from django.db import transaction
        with transaction.atomic():
            WorkflowIA.objects.select_for_update().filter(ativo=True).exclude(pk=self.pk).update(ativo=False)
            self.ativo = True
            self.save(update_fields=['ativo'])

    def desativar(self):
        self.ativo = False
        self.save(update_fields=['ativo'])


class WorkflowIATier(models.Model):
    """Um tier (nível) dentro de um WorkflowIA — modelo Claude e sua ordem na cascade."""

    MODELO_CHOICES = [
        ('claude-haiku-4-5-20251001', 'Claude Haiku 4.5'),
        ('claude-sonnet-5',           'Claude Sonnet 5'),
        ('claude-opus-4-8',           'Claude Opus 4.8'),
        # Legado: ainda disponível na API, mas a doc recomenda migrar.
        ('claude-sonnet-4-6',         'Claude Sonnet 4.6 (legado)'),
    ]

    workflow   = models.ForeignKey(WorkflowIA, on_delete=models.CASCADE, related_name='tiers')
    modelo     = models.CharField(max_length=60, choices=MODELO_CHOICES, verbose_name='Modelo')
    ordem      = models.PositiveSmallIntegerField(verbose_name='Ordem')
    habilitado = models.BooleanField(default=True, verbose_name='Habilitado')

    class Meta:
        verbose_name = 'Tier do Workflow de IA'
        verbose_name_plural = 'Tiers do Workflow de IA'
        ordering = ['workflow', 'ordem']
        unique_together = [['workflow', 'ordem']]

    def __str__(self):
        return f'{self.workflow.nome} — Tier {self.ordem}: {self.modelo}'
