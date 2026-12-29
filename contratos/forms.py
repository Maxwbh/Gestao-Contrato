"""
Formulários do app Contratos

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django import forms
from django.db.models import Q
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Field, Row, Column, HTML
from decimal import Decimal
from .models import Contrato, IndiceReajuste
from core.models import Imovel, Comprador, Imobiliaria
from core.forms import CompradorForm


def _compradores_do_form(user, instance=None):
    """D17: compradores ativos no escopo do usuário (vínculo ou contrato).

    Na edição, o comprador atual do contrato continua na lista. Sem `user`
    (uso interno) a lista não é restringida.
    """
    from core.models import compradores_visiveis
    qs = Comprador.objects.filter(ativo=True)
    if user is not None:
        qs = compradores_visiveis(user, qs)
    if instance is not None and getattr(instance, 'pk', None) and instance.comprador_id:
        qs = Comprador.objects.filter(Q(pk__in=qs.values('pk')) | Q(pk=instance.comprador_id))
    return qs


# UX31: rótulos curtos (cabem numa linha) para o cadastro e o assistente de
# contrato; a explicação de cada campo fica no ⓘ (help_text).
ROTULOS_CONTRATO = {
    'numero_contrato': 'Nº do contrato',
    'data_contrato': 'Data do contrato',
    'data_primeiro_vencimento': '1º vencimento',
    'valor_total': 'Valor total',
    'valor_entrada': 'Entrada',
    'tipo_amortizacao': 'Amortização',
    'numero_parcelas': 'Nº de parcelas',
    'dia_vencimento': 'Dia do vencimento',
    'percentual_juros_mora': 'Juros de mora (%)',
    'percentual_multa': 'Multa (%)',
    'tipo_correcao': 'Índice de correção',
    'prazo_reajuste_meses': 'Reajuste a cada (meses)',
    'tipo_correcao_fallback': 'Índice substituto',
    'spread_reajuste': 'Spread (p.p.)',
    'reajuste_piso': 'Piso (%)',
    'reajuste_teto': 'Teto (%)',
    'intermediarias_reduzem_pmt': 'Intermediárias reduzem a parcela mensal',
    'intermediarias_reajustadas': 'Intermediárias reajustadas pelo índice',
    'percentual_fruicao': 'Taxa de fruição (% a.m.)',
    'percentual_multa_rescisao_penal': 'Multa penal (%)',
    'percentual_multa_rescisao_adm': 'Despesas administrativas (%)',
    'percentual_cessao': 'Taxa de cessão de direitos (%)',
    'usar_config_boleto_imobiliaria': 'Usar os padrões de boleto da imobiliária',
    'conta_bancaria_padrao': 'Conta bancária',
    'metodo_cobranca': 'Método de cobrança',
    'tipo_valor_multa': 'Multa em',
    'valor_multa_boleto': 'Multa do boleto',
    'tipo_valor_juros': 'Juros em',
    'valor_juros_boleto': 'Juros ao dia',
    'dias_carencia_boleto': 'Dias sem encargos',
    'tipo_valor_desconto': 'Desconto em',
    'valor_desconto_boleto': 'Desconto',
    'dias_desconto_boleto': 'Dias para desconto',
    'observacoes': 'Observações',
}
# Opções curtas na lista; o detalhe de cada sistema está no ⓘ.
OPCOES_AMORTIZACAO = [('PRICE', 'Tabela Price'), ('SAC', 'SAC')]
TEXTO_NAO_ALTERAVEL = 'Não pode ser alterado depois que o contrato é criado.'


def _aplicar_rotulos_contrato(form):
    """Rótulos curtos, opções de amortização e "Selecione" nas listas."""
    for nome, rotulo in ROTULOS_CONTRATO.items():
        if nome in form.fields:
            form.fields[nome].label = rotulo
    if 'tipo_amortizacao' in form.fields:
        validos = {v for v, _ in form.fields['tipo_amortizacao'].choices}
        form.fields['tipo_amortizacao'].choices = [o for o in OPCOES_AMORTIZACAO if o[0] in validos]
    for nome in ('imobiliaria', 'comprador', 'imovel'):
        if nome in form.fields:
            form.fields[nome].empty_label = 'Selecione'
    if 'conta_bancaria_padrao' in form.fields:
        form.fields['conta_bancaria_padrao'].empty_label = 'Conta principal da imobiliária'
    if 'tipo_correcao_fallback' in form.fields:
        campo = form.fields['tipo_correcao_fallback']
        campo.choices = [('', 'Nenhum')] + [c for c in campo.choices if c[0]]


class ContratoForm(forms.ModelForm):
    """Formulário para cadastro de Contrato"""

    class Meta:
        model = Contrato
        fields = [
            'imobiliaria', 'imovel', 'comprador',
            'numero_contrato', 'data_contrato', 'data_primeiro_vencimento',
            'valor_total', 'valor_entrada',
            'numero_parcelas', 'dia_vencimento',
            'tipo_amortizacao',
            'percentual_juros_mora', 'percentual_multa',
            'tipo_correcao', 'prazo_reajuste_meses', 'tipo_correcao_fallback',
            'spread_reajuste', 'reajuste_piso', 'reajuste_teto',
            'intermediarias_reduzem_pmt', 'intermediarias_reajustadas',
            'percentual_fruicao', 'percentual_multa_rescisao_penal',
            'percentual_multa_rescisao_adm', 'percentual_cessao',
            'usar_config_boleto_imobiliaria', 'conta_bancaria_padrao',
            'metodo_cobranca',
            'tipo_valor_multa', 'valor_multa_boleto',
            'tipo_valor_juros', 'valor_juros_boleto', 'dias_carencia_boleto',
            'tipo_valor_desconto', 'valor_desconto_boleto', 'dias_desconto_boleto',
            'instrucao_boleto_1', 'instrucao_boleto_2', 'instrucao_boleto_3',
            'status', 'observacoes',
        ]
        widgets = {
            'data_contrato': forms.DateInput(
                attrs={'type': 'text', 'class': 'form-control mask-date', 'placeholder': 'DD/MM/AAAA', 'maxlength': '10'},
                format='%d/%m/%Y'
            ),
            'data_primeiro_vencimento': forms.DateInput(
                attrs={'type': 'text', 'class': 'form-control mask-date', 'placeholder': 'DD/MM/AAAA', 'maxlength': '10'},
                format='%d/%m/%Y'
            ),
            'valor_total': forms.TextInput(attrs={
                'data-mask': 'moeda', 'placeholder': 'R$ 350.000,00'
            }),
            'valor_entrada': forms.TextInput(attrs={
                'data-mask': 'moeda', 'placeholder': 'R$ 100.000,00'
            }),
            'numero_parcelas': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': 'Ex.: 120'
            }),
            'dia_vencimento': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': 'Ex.: 10'
            }),
            'percentual_juros_mora': forms.TextInput(attrs={
                'data-mask': 'pct2', 'placeholder': '1,00 %'
            }),
            'percentual_multa': forms.TextInput(attrs={
                'data-mask': 'pct2', 'placeholder': '2,00 %'
            }),
            'prazo_reajuste_meses': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': '12'
            }),
            'spread_reajuste': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,0000 %'
            }),
            'reajuste_piso': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,0000 %'
            }),
            'reajuste_teto': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '15,0000 %'
            }),
            'percentual_fruicao': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,5000 %'
            }),
            'percentual_multa_rescisao_penal': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '10,0000 %'
            }),
            'percentual_multa_rescisao_adm': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '12,0000 %'
            }),
            'percentual_cessao': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '3,0000 %'
            }),
            'valor_multa_boleto': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_multa',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '2,00'
            }),
            'valor_juros_boleto': forms.TextInput(attrs={
                'data-mask': 'pct4',
                'data-mask-switch': 'id_tipo_valor_juros',
                'data-mask-moeda': 'decimal4',
                'data-mask-pct': 'pct4',
                'placeholder': '0,0333'
            }),
            'dias_carencia_boleto': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': '0'
            }),
            'valor_desconto_boleto': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_desconto',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '0,00'
            }),
            'dias_desconto_boleto': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': '0'
            }),
            'instrucao_boleto_1': forms.TextInput(attrs={
                'placeholder': 'Ex.: Após o vencimento, cobrar multa e juros'
            }),
            'instrucao_boleto_2': forms.TextInput(attrs={
                'placeholder': 'Ex.: Não receber 30 dias após o vencimento'
            }),
            'instrucao_boleto_3': forms.TextInput(attrs={
                'placeholder': 'Instrução adicional (opcional)'
            }),
            'observacoes': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Anotações internas sobre o contrato'
            }),
        }

    def _limitar_metodos_cobranca(self):
        """
        Restringe as opções de `metodo_cobranca` aos métodos habilitados na
        imobiliária do contrato (Imobiliaria.metodos_cobranca).

        A imobiliária é resolvida do POST, do initial ou da instância — nessa
        ordem — porque o formulário serve à criação e à edição. O método já
        gravado no contrato é preservado na lista mesmo que tenha sido
        desabilitado depois, para a edição não perder o dado.
        """
        campo = self.fields.get('metodo_cobranca')
        if campo is None:
            return

        origem = ((self.data.get('imobiliaria') if self.data else None)
                  or self.initial.get('imobiliaria')
                  or getattr(self.instance, 'imobiliaria_id', None))
        imob = origem if isinstance(origem, Imobiliaria) else (
            Imobiliaria.objects.filter(pk=origem).first() if origem else None)

        habilitados = list(imob.metodos_oferecidos()) if imob else []
        if not habilitados:
            return  # imobiliária indefinida ou sem restrição: mantém tudo

        atual = getattr(self.instance, 'metodo_cobranca', '') or ''
        permitidos = set(habilitados) | ({atual} if atual else set())
        campo.choices = [(v, r) for v, r in campo.choices if not v or v in permitidos]
        campo.help_text = (
            f'Métodos habilitados em {imob.nome}. Para liberar outros, '
            'ajuste o cadastro da imobiliária.'
        )

    ROTULOS_CURTOS = ROTULOS_CONTRATO
    OPCOES_AMORTIZACAO = OPCOES_AMORTIZACAO

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_rotulos_contrato(self)

        # Adicionar classes Bootstrap
        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'

        # Filtrar apenas imóveis disponíveis (ou o imóvel atual se editando)
        if self.instance and self.instance.pk:
            imoveis = Imovel.objects.filter(
                Q(disponivel=True, ativo=True) |
                Q(pk=self.instance.imovel_id)
            )
        else:
            imoveis = Imovel.objects.filter(
                disponivel=True, ativo=True
            )

        # Importar ContaBancaria para o queryset
        from core.models import ContaBancaria
        imobiliarias = Imobiliaria.objects.filter(ativo=True)
        contas = ContaBancaria.objects.filter(ativo=True)
        if user is not None:
            # HU-01: isolamento — só imobiliárias (e seus imóveis e contas) do
            # usuário; escolha fora do escopo vira erro de validação do campo.
            from core.models import get_imobiliarias_usuario
            imobiliarias = get_imobiliarias_usuario(user)
            imoveis = imoveis.filter(imobiliaria__in=imobiliarias)
            contas = contas.filter(imobiliaria__in=imobiliarias)

        # Filtrar apenas compradores e imobiliárias ativos
        self.fields['imovel'].queryset = imoveis
        self.fields['comprador'].queryset = _compradores_do_form(user, self.instance)
        self.fields['imobiliaria'].queryset = imobiliarias
        self.fields['conta_bancaria_padrao'].queryset = contas

        # Método de cobrança: oferecer somente os métodos HABILITADOS na
        # imobiliária. Antes o select listava todos e o usuário só descobria a
        # indisponibilidade no erro de validação, depois de salvar.
        self._limitar_metodos_cobranca()

        # Na edição, valores e prazo ficam travados (as parcelas já foram geradas)
        if self.instance and self.instance.pk:
            for nome in ('numero_parcelas', 'valor_total', 'valor_entrada'):
                self.fields[nome].disabled = True
                self.fields[nome].help_text = TEXTO_NAO_ALTERAVEL

        def F(nome, classe='mb-2'):
            """Campo com o asterisco vermelho padrão quando é obrigatório."""
            campo = self.fields[nome]
            if campo.required and not campo.disabled and not isinstance(campo.widget, forms.CheckboxInput):
                classe += ' campo-obrigatorio'
            return Field(nome, wrapper_class=classe)

        # Layout crispy forms
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            # Legenda
            HTML('''
                <div class="legenda-campos mb-3">
                    <i class="fas fa-info-circle me-1"></i>
                    <span class="obrigatorio">* Campos obrigatórios</span>
                    <span class="ms-3 opcional">Os demais são opcionais ou já vêm preenchidos</span>
                </div>
            '''),

            # Card: Partes do Contrato
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-users me-2"></i><strong>Partes do contrato</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('imobiliaria'), css_class='col-md-4'),
                Column(F('comprador'), css_class='col-md-4'),
                Column(F('imovel'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Card: Dados do Contrato
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-file-alt me-2"></i><strong>Dados do contrato</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('numero_contrato'), css_class='col-md-4'),
                Column(F('data_contrato'), css_class='col-md-4'),
                Column(F('status'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Card: Valores
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-dollar-sign me-2"></i><strong>Valores</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('valor_total'), css_class='col-md-6'),
                Column(F('valor_entrada'), css_class='col-md-6'),
            ),
            HTML('''
                <div class="row mt-2">
                    <div class="col-md-6">
                        <small class="text-muted">Valor financiado</small>
                        <div id="valor-financiado" class="valor-calculado">R$ 0,00</div>
                    </div>
                    <div class="col-md-6">
                        <small class="text-muted">Parcela estimada, sem juros</small>
                        <div id="valor-parcela" class="valor-calculado">R$ 0,00</div>
                    </div>
                </div>
            '''),
            HTML('</div></div>'),

            # Card: Parcelas
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-calendar-alt me-2"></i><strong>Parcelas</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('tipo_amortizacao'), css_class='col-md-3'),
                Column(F('numero_parcelas'), css_class='col-md-3'),
                Column(F('dia_vencimento'), css_class='col-md-3'),
                Column(F('data_primeiro_vencimento'), css_class='col-md-3'),
            ),
            HTML('</div></div>'),

            # Card: Juros e Multa por Atraso
            HTML('''
                <div class="card mb-3">
                    <div class="card-header py-2">
                        <i class="fas fa-percentage me-2"></i><strong>Juros e multa por atraso</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('percentual_juros_mora'), css_class='col-md-6'),
                Column(F('percentual_multa'), css_class='col-md-6'),
            ),
            HTML('</div></div>'),

            # Card: Correção monetária
            HTML('''
                <div class="card mb-3">
                    <div class="card-header py-2">
                        <i class="fas fa-chart-line me-2"></i><strong>Correção monetária e reajuste</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('tipo_correcao'), css_class='col-md-4'),
                Column(F('prazo_reajuste_meses'), css_class='col-md-4'),
                Column(F('tipo_correcao_fallback'), css_class='col-md-4'),
            ),
            Row(
                Column(F('spread_reajuste'), css_class='col-md-4'),
                Column(F('reajuste_piso'), css_class='col-md-4'),
                Column(F('reajuste_teto'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Card: Cláusulas
            HTML('''
                <div class="card mb-3">
                    <div class="card-header py-2">
                        <i class="fas fa-gavel me-2"></i><strong>Cláusulas de rescisão e cessão</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('percentual_fruicao'), css_class='col-md-6'),
                Column(F('percentual_multa_rescisao_penal'), css_class='col-md-6'),
                Column(F('percentual_multa_rescisao_adm'), css_class='col-md-6'),
                Column(F('percentual_cessao'), css_class='col-md-6'),
            ),
            HTML('</div></div>'),

            # Card: Intermediárias
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-layer-group me-2"></i><strong>Parcelas intermediárias</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('intermediarias_reduzem_pmt'), css_class='col-md-6'),
                Column(F('intermediarias_reajustadas'), css_class='col-md-6'),
            ),
            HTML('</div></div>'),

            # Card: Boleto
            HTML('''
                <div class="card mb-3">
                    <div class="card-header py-2">
                        <i class="fas fa-barcode me-2"></i><strong>Boleto</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(F('usar_config_boleto_imobiliaria'), css_class='col-md-6'),
                Column(F('conta_bancaria_padrao'), css_class='col-md-6'),
            ),
            Row(
                Column(F('metodo_cobranca'), css_class='col-md-6'),
            ),
            HTML('<div id="boleto-config-personalizada">'),
            Row(
                Column(F('tipo_valor_multa'), css_class='col-md-3'),
                Column(F('valor_multa_boleto'), css_class='col-md-3'),
                Column(F('tipo_valor_juros'), css_class='col-md-3'),
                Column(F('valor_juros_boleto'), css_class='col-md-3'),
            ),
            Row(
                Column(F('dias_carencia_boleto'), css_class='col-md-4'),
                Column(F('tipo_valor_desconto'), css_class='col-md-4'),
                Column(F('valor_desconto_boleto'), css_class='col-md-2'),
                Column(F('dias_desconto_boleto'), css_class='col-md-2'),
            ),
            Row(
                Column(F('instrucao_boleto_1'), css_class='col-md-4'),
                Column(F('instrucao_boleto_2'), css_class='col-md-4'),
                Column(F('instrucao_boleto_3'), css_class='col-md-4'),
            ),
            HTML('</div>'),
            HTML('</div></div>'),

            # Card: Observações
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-sticky-note me-2"></i><strong>Observações</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            F('observacoes', 'mb-0 sem-rotulo'),
            HTML('</div></div>'),

            # Botoes
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'contratos:listar' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar contrato
                    </button>
                </div>
            ''')
        )

    def clean(self):
        cleaned_data = super().clean()
        valor_total = cleaned_data.get('valor_total')
        valor_entrada = cleaned_data.get('valor_entrada')

        if valor_total and valor_entrada:
            if valor_entrada >= valor_total:
                raise forms.ValidationError({
                    'valor_entrada': 'O valor de entrada deve ser menor que o valor total.'
                })

        return cleaned_data


class IndiceReajusteForm(forms.ModelForm):
    """Formulário para cadastro de Índice de Reajuste"""

    class Meta:
        model = IndiceReajuste
        fields = ['tipo_indice', 'ano', 'mes', 'valor', 'valor_acumulado_ano',
                  'valor_acumulado_12m', 'numero_indice', 'fonte']
        widgets = {
            'ano': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': 'Ex: 2024'
            }),
            'tipo_indice': forms.Select(choices=[
                ('IPCA', 'IPCA - Índice de Preços ao Consumidor Amplo'),
                ('IGPM', 'IGP-M - Índice Geral de Preços do Mercado'),
                ('INCC', 'INCC - Índice Nacional de Custo da Construção'),
                ('IGPDI', 'IGP-DI - Índice Geral de Preços - Disponibilidade Interna'),
                ('INPC', 'INPC - Índice Nacional de Preços ao Consumidor'),
                ('TR', 'TR - Taxa Referencial'),
                ('SELIC', 'SELIC - Taxa Básica de Juros'),
            ]),
            'mes': forms.Select(choices=[
                (1, 'Janeiro'), (2, 'Fevereiro'), (3, 'Março'),
                (4, 'Abril'), (5, 'Maio'), (6, 'Junho'),
                (7, 'Julho'), (8, 'Agosto'), (9, 'Setembro'),
                (10, 'Outubro'), (11, 'Novembro'), (12, 'Dezembro'),
            ]),
            'valor': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,5200 %'
            }),
            'valor_acumulado_ano': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '3,2100 %'
            }),
            'valor_acumulado_12m': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '4,6200 %'
            }),
            'numero_indice': forms.TextInput(attrs={
                'placeholder': 'Ex: 7640,1500'
            }),
            'fonte': forms.TextInput(attrs={
                'placeholder': 'Ex: IBGE, BCB, FGV'
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # rótulos curtos (cabem numa linha); a explicação fica no ⓘ
        for nome, rotulo in (('valor_acumulado_ano', 'Acum. no ano (%)'),
                             ('valor_acumulado_12m', 'Acum. 12 meses (%)'),
                             ('numero_indice', 'Número-índice')):
            if nome in self.fields:
                self.fields[nome].label = rotulo

        # Adicionar classes Bootstrap
        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                else:
                    field.widget.attrs['class'] = 'form-control'

        # Layout crispy forms
        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            # Card: Dados do Índice (Obrigatório)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-chart-line me-2"></i><strong>Dados do Indice</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('tipo_indice', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
                Column(Field('ano', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
                Column(Field('mes', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
            ),
            Row(
                Column(Field('valor', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
                Column(Field('valor_acumulado_ano', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('valor_acumulado_12m', wrapper_class='mb-2'), css_class='col-md-4'),
            ),
            Row(
                Column(Field('numero_indice', wrapper_class='mb-2'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Card: Fonte (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-info-circle me-2"></i><strong>Informacoes Adicionais</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Field('fonte', wrapper_class='mb-0'),
            HTML('</div></div>'),

            # Botoes
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'contratos:indices_listar' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar Indice
                    </button>
                </div>
            ''')
        )

    def clean(self):
        cleaned_data = super().clean()
        tipo_indice = cleaned_data.get('tipo_indice')
        ano = cleaned_data.get('ano')
        mes = cleaned_data.get('mes')

        # Verificar duplicidade (exceto na edição)
        if tipo_indice and ano and mes:
            qs = IndiceReajuste.objects.filter(
                tipo_indice=tipo_indice,
                ano=ano,
                mes=mes
            )
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)

            if qs.exists():
                raise forms.ValidationError(
                    f'Já existe um índice {tipo_indice} cadastrado para {mes:02d}/{ano}.'
                )

        return cleaned_data


class RetificacaoIndiceForm(forms.ModelForm):
    """D14 (HU-15): retificação de índice já utilizado em reajuste.

    Tipo, mês e ano não mudam (a retificação corrige o valor publicado do
    mesmo mês); o motivo é obrigatório e vai para o histórico.
    """
    CAMPOS_HISTORICO = ['valor', 'valor_acumulado_ano', 'valor_acumulado_12m',
                        'numero_indice', 'fonte']

    motivo = forms.CharField(
        label='Motivo da retificação',
        widget=forms.Textarea(attrs={
            'rows': 3, 'class': 'form-control',
            'placeholder': 'Ex.: o IBGE republicou o índice de março com novo valor.'}),
        help_text='Obrigatório. Fica registrado no histórico do índice.',
    )

    class Meta:
        model = IndiceReajuste
        fields = ['valor', 'valor_acumulado_ano', 'valor_acumulado_12m',
                  'numero_indice', 'fonte']
        widgets = {
            k: v for k, v in IndiceReajusteForm.Meta.widgets.items()
            if k in ('valor', 'valor_acumulado_ano', 'valor_acumulado_12m',
                     'numero_indice', 'fonte')
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')

    def clean_motivo(self):
        motivo = (self.cleaned_data.get('motivo') or '').strip()
        if not motivo:
            raise forms.ValidationError('Informe o motivo da retificação.')
        return motivo

    def clean(self):
        cleaned = super().clean()
        if not self.errors and not self.has_changed_valores():
            raise forms.ValidationError(
                'Nenhum valor foi alterado. A retificação precisa mudar ao menos um campo.')
        return cleaned

    def has_changed_valores(self):
        return any(f in self.changed_data for f in self.CAMPOS_HISTORICO)


# =============================================================================
# WIZARD — Contrato com Tabela Price + Intermediárias
# =============================================================================

class ContratoWizardBasicoForm(forms.ModelForm):
    """Wizard Step 1: Dados básicos do contrato"""

    class Meta:
        model = Contrato
        fields = [
            'imobiliaria', 'imovel', 'comprador',
            'numero_contrato', 'data_contrato', 'data_primeiro_vencimento',
            'valor_total', 'valor_entrada',
            'numero_parcelas', 'dia_vencimento',
            'tipo_amortizacao',
            'percentual_juros_mora', 'percentual_multa',
            'tipo_correcao', 'prazo_reajuste_meses', 'tipo_correcao_fallback',
            'spread_reajuste', 'reajuste_piso', 'reajuste_teto',
            'observacoes',
        ]
        widgets = {
            'data_contrato': forms.DateInput(
                attrs={'type': 'text', 'class': 'form-control mask-date', 'placeholder': 'DD/MM/AAAA', 'maxlength': '10'},
                format='%d/%m/%Y',
            ),
            'data_primeiro_vencimento': forms.DateInput(
                attrs={'type': 'text', 'class': 'form-control mask-date', 'placeholder': 'DD/MM/AAAA', 'maxlength': '10'},
                format='%d/%m/%Y',
            ),
            'numero_contrato': forms.TextInput(attrs={
                'autocomplete': 'off',
            }),
            'valor_total': forms.TextInput(attrs={
                'data-mask': 'moeda', 'placeholder': 'R$ 350.000,00',
            }),
            'valor_entrada': forms.TextInput(attrs={
                'data-mask': 'moeda', 'placeholder': 'R$ 100.000,00',
            }),
            'numero_parcelas': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': 'Ex.: 120',
            }),
            'dia_vencimento': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': 'Ex.: 10',
            }),
            'tipo_amortizacao': forms.Select(),
            'percentual_juros_mora': forms.TextInput(attrs={
                'data-mask': 'pct2', 'placeholder': '1,00 %',
            }),
            'percentual_multa': forms.TextInput(attrs={
                'data-mask': 'pct2', 'placeholder': '2,00 %',
            }),
            'tipo_correcao': forms.Select(),
            'prazo_reajuste_meses': forms.TextInput(attrs={
                'data-mask': 'inteiro', 'placeholder': '12',
            }),
            'tipo_correcao_fallback': forms.Select(),
            'spread_reajuste': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,0000 %',
            }),
            'reajuste_piso': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '0,0000 %',
            }),
            'reajuste_teto': forms.TextInput(attrs={
                'data-mask': 'pct4', 'placeholder': '15,0000 %',
            }),
            'observacoes': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Anotações internas sobre o contrato'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_rotulos_contrato(self)
        # no assistente a unidade ("meses") fica ao lado do campo
        if 'prazo_reajuste_meses' in self.fields:
            self.fields['prazo_reajuste_meses'].label = 'Reajuste a cada'
        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'
        imobiliarias = Imobiliaria.objects.filter(ativo=True)
        imoveis = Imovel.objects.filter(disponivel=True, ativo=True)
        if user is not None:
            # HU-01: isolamento — só imobiliárias (e seus imóveis) do usuário;
            # escolha fora do escopo vira erro de validação do campo.
            from core.models import get_imobiliarias_usuario
            imobiliarias = get_imobiliarias_usuario(user)
            imoveis = imoveis.filter(imobiliaria__in=imobiliarias)
        self.fields['imovel'].queryset = imoveis
        self.fields['comprador'].queryset = _compradores_do_form(user, self.instance)
        self.fields['imobiliaria'].queryset = imobiliarias

    def clean(self):
        cleaned_data = super().clean()
        valor_total = cleaned_data.get('valor_total')
        valor_entrada = cleaned_data.get('valor_entrada')
        if valor_total and valor_entrada and valor_entrada >= valor_total:
            raise forms.ValidationError({'valor_entrada': 'O valor de entrada deve ser menor que o valor total.'})
        return cleaned_data

    def cleaned_data_serializable(self):
        """Returns cleaned_data with all values serialized for JSON session storage"""
        from datetime import date
        data = {}
        for k, v in self.cleaned_data.items():
            if isinstance(v, Decimal):
                data[k] = str(v)
            elif isinstance(v, date):
                data[k] = v.isoformat()
            elif hasattr(v, 'pk'):  # FK / model instance
                data[k] = v.pk
            elif v is None:
                data[k] = None
            else:
                data[k] = v
        return data


class TabelaJurosForm(forms.Form):
    """Linha de TabelaJurosContrato no wizard step 2"""
    ciclo_inicio = forms.IntegerField(
        min_value=1, max_value=100,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'inteiro', 'placeholder': '1'}),
        label='Ciclo Início'
    )
    ciclo_fim = forms.IntegerField(
        min_value=1, max_value=100, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'inteiro', 'placeholder': '(em aberto)'}),
        label='Ciclo Fim'
    )
    juros_mensal = forms.DecimalField(
        max_digits=8, decimal_places=4,
        min_value=0, max_value=100,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'pct4', 'placeholder': '0,6000 %'}),
        label='Taxa Mensal (%)'
    )
    observacoes = forms.CharField(
        required=False, max_length=200,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'placeholder': 'Opcional'}),
        label='Observações'
    )

    def clean(self):
        cleaned_data = super().clean()
        inicio = cleaned_data.get('ciclo_inicio')
        fim = cleaned_data.get('ciclo_fim')
        if inicio and fim and fim < inicio:
            raise forms.ValidationError('Ciclo Fim deve ser maior ou igual ao Ciclo Início.')
        return cleaned_data


class CompradorRapidoForm(CompradorForm):
    """
    HU-01: cadastro rápido do comprador dentro do assistente do contrato.
    Só identificação e contato; o restante é completado depois no cadastro.
    Mantém as regras do cadastro completo (CPF/CNPJ obrigatório e vínculo
    com a imobiliária do operador — D17).
    """

    class Meta(CompradorForm.Meta):
        fields = ['tipo_pessoa', 'nome', 'cpf', 'cnpj', 'celular', 'email']


class IntermediariaPadraoForm(forms.Form):
    """Criação de intermediárias por padrão (valor + intervalo + count)"""
    valor = forms.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
        widget=forms.TextInput(attrs={'class': 'form-control', 'data-mask': 'moeda', 'placeholder': 'R$ 0,00', 'title': 'Valor em reais de cada prestação intermediária'}),
        label='Valor (R$)'
    )
    intervalo_meses = forms.IntegerField(
        min_value=1, max_value=360,
        initial=6,
        widget=forms.TextInput(attrs={'class': 'form-control', 'data-mask': 'inteiro', 'placeholder': '6', 'title': 'Número de meses entre cada ocorrência (ex: 6 = semestral, 12 = anual)'}),
        label='Intervalo (meses)'
    )
    numero_ocorrencias = forms.IntegerField(
        min_value=1, max_value=60,
        widget=forms.TextInput(attrs={'class': 'form-control', 'data-mask': 'inteiro', 'placeholder': '1', 'title': 'Quantas vezes essa prestação intermediária ocorrerá'}),
        label='Número de Ocorrências'
    )
    mes_inicio = forms.IntegerField(
        min_value=1, max_value=360,
        initial=6,
        widget=forms.TextInput(attrs={'class': 'form-control', 'data-mask': 'inteiro', 'placeholder': '6', 'title': 'Número do mês do contrato em que ocorre a primeira intermediária (ex: 6 = no 6º mês)'}),
        label='Mês do Primeiro Vencimento'
    )

    def gerar_intermediarias(self):
        """Retorna lista de dicts {numero_sequencial, mes_vencimento, valor}"""
        valor = self.cleaned_data['valor']
        intervalo = self.cleaned_data['intervalo_meses']
        count = self.cleaned_data['numero_ocorrencias']
        mes_inicio = self.cleaned_data['mes_inicio']
        resultado = []
        for i in range(count):
            mes = mes_inicio + i * intervalo
            resultado.append({
                'numero_sequencial': i + 1,
                'mes_vencimento': mes,
                'valor': valor,
            })
        return resultado

    def gerar_intermediarias_serializable(self):
        """Same as gerar_intermediarias but values are JSON-serializable"""
        rows = self.gerar_intermediarias()
        return [
            {'numero_sequencial': r['numero_sequencial'],
             'mes_vencimento': r['mes_vencimento'],
             'valor': str(r['valor'])}
            for r in rows
        ]


class IntermediariaManualForm(forms.Form):
    """Linha individual de intermediária (modo manual)"""
    numero_sequencial = forms.IntegerField(
        min_value=1, max_value=60,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'inteiro', 'placeholder': '1'}),
        label='Seq.'
    )
    mes_vencimento = forms.IntegerField(
        min_value=1, max_value=360,
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'inteiro', 'placeholder': '1'}),
        label='Mês'
    )
    valor = forms.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0.01'),
        widget=forms.TextInput(attrs={'class': 'form-control form-control-sm', 'data-mask': 'moeda', 'placeholder': 'R$ 0,00'}),
        label='Valor (R$)'
    )
