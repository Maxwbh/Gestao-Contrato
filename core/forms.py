"""
Formulários do app Core

Desenvolvedor: Maxwell da Silva Oliveira
Email: maxwbh@gmail.com
"""
from django import forms
from django.core.exceptions import ValidationError
from crispy_forms.helper import FormHelper
from crispy_forms.layout import Layout, Row, Column, Div, HTML, Field
from crispy_forms.bootstrap import PrependedText, AppendedText
from .models import (
    Contabilidade, Imobiliaria, Imovel, Comprador,
    ContaBancaria,
    AcessoUsuario,
    MetodoCobranca,
)
from django.contrib.auth import get_user_model
from django.utils.formats import number_format
import logging
import re

logger = logging.getLogger(__name__)


class ContabilidadeForm(forms.ModelForm):
    """Formulário para cadastro de Contabilidade"""

    class Meta:
        model = Contabilidade
        fields = [
            'nome', 'razao_social', 'cnpj',
            'endereco', 'telefone', 'email', 'responsavel'
        ]
        widgets = {
            'cnpj': forms.TextInput(attrs={'placeholder': '00.000.000/0000-00 (opcional)', 'maxlength': '20'}),
            'endereco': forms.Textarea(attrs={'rows': 2}),
            'telefone': forms.TextInput(attrs={'placeholder': '(00) 0000-0000'}),
            'email': forms.EmailInput(attrs={'placeholder': 'contato@contabilidade.com'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # CNPJ é opcional
        self.fields['cnpj'].required = False

        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                else:
                    field.widget.attrs['class'] = 'form-control'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            # Legenda
            HTML('''
                <div class="legenda-campos">
                    <i class="fas fa-info-circle me-1"></i>
                    <span class="obrigatorio">* Campos obrigatorios</span>
                    <span class="ms-3 opcional">Demais campos sao opcionais</span>
                </div>
            '''),

            # Card: Informacoes da Contabilidade (Obrigatorio)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-calculator me-2"></i><strong>Informacoes da Contabilidade</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('nome', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                Column(Field('cnpj', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            Field('razao_social', wrapper_class='mb-2'),
            HTML('</div></div>'),

            # Card: Contato (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-phone me-2"></i><strong>Contato</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Field('endereco', wrapper_class='mb-2'),
            Row(
                Column(Field('telefone', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('email', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('responsavel', wrapper_class='mb-2'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Botoes
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'core:listar_contabilidades' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar Contabilidade
                    </button>
                </div>
            ''')
        )


class CompradorForm(forms.ModelForm):
    """Formulário para cadastro de Comprador (PF ou PJ)"""

    class Meta:
        model = Comprador
        fields = [
            'tipo_pessoa',
            # Campo compartilhado (Nome/Razão Social)
            'nome',
            # Campos PF
            'cpf', 'rg', 'data_nascimento', 'estado_civil', 'profissao',
            # Campos PJ
            'cnpj', 'nome_fantasia', 'inscricao_estadual', 'inscricao_municipal',
            'responsavel_legal', 'responsavel_cpf',
            # Endereço (ambos)
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            # Contato (ambos)
            'telefone', 'celular', 'email',
            'notificar_email', 'notificar_sms', 'notificar_whatsapp',
            # Cônjuge (apenas PF)
            'conjuge_nome', 'conjuge_cpf', 'conjuge_rg',
            # Observações
            'observacoes'
        ]
        widgets = {
            'tipo_pessoa': forms.RadioSelect(attrs={'class': 'form-check-input'}),
            'data_nascimento': forms.DateInput(
                attrs={'type': 'text', 'class': 'form-control mask-date', 'placeholder': 'DD/MM/AAAA', 'maxlength': '10'},
                format='%d/%m/%Y'
            ),
            'observacoes': forms.Textarea(attrs={'rows': 2, 'class': 'form-control'}),
            'cep': forms.TextInput(attrs={
                'placeholder': '00000-000',
                'data-viacep': 'true',
                'class': 'form-control cep-input mask-cep',
                'maxlength': '9'
            }),
            'cpf': forms.TextInput(attrs={'placeholder': '000.000.000-00', 'maxlength': '14', 'class': 'form-control mask-cpf'}),
            'cnpj': forms.TextInput(attrs={'placeholder': 'AA.BBB.000/0001-00', 'maxlength': '18', 'class': 'form-control mask-cnpj'}),
            'responsavel_cpf': forms.TextInput(attrs={'placeholder': '000.000.000-00', 'maxlength': '14', 'class': 'form-control mask-cpf'}),
            'conjuge_cpf': forms.TextInput(attrs={'placeholder': '000.000.000-00', 'maxlength': '14', 'class': 'form-control mask-cpf'}),
            'telefone': forms.TextInput(attrs={'placeholder': '(00) 0000-0000', 'class': 'form-control mask-phone'}),
            'celular': forms.TextInput(attrs={'placeholder': '(00) 00000-0000', 'class': 'form-control mask-phone'}),
            'email': forms.EmailInput(attrs={'placeholder': 'email@exemplo.com'}),
            'numero': forms.TextInput(attrs={'placeholder': 'Nº'}),
            'nome': forms.TextInput(attrs={'placeholder': 'Ex.: Maria da Silva'}),
            'rg': forms.TextInput(attrs={'placeholder': 'Ex.: MG-12.345.678'}),
            'profissao': forms.TextInput(attrs={'placeholder': 'Ex.: Engenheira'}),
            'nome_fantasia': forms.TextInput(attrs={'placeholder': 'Ex.: Construtora Exemplo'}),
            'responsavel_legal': forms.TextInput(attrs={'placeholder': 'Nome completo do representante'}),
            'complemento': forms.TextInput(attrs={'placeholder': 'Ex.: Apto 101'}),
            'conjuge_rg': forms.TextInput(attrs={'placeholder': 'Ex.: MG-12.345.678'}),
            'estado': forms.Select(attrs={'class': 'form-select'}),
            'estado_civil': forms.Select(attrs={'class': 'form-select'}),
        }
        labels = {
            'tipo_pessoa': 'Tipo de Pessoa',
            # o JS troca para "Razão social" quando o tipo é pessoa jurídica
            'nome': 'Nome completo',
            'notificar_email': 'E-mail',
            'notificar_sms': 'SMS',
            'notificar_whatsapp': 'WhatsApp',
        }

    MSG_SEM_IMOBILIARIA = (
        'Seu usuário não tem acesso a nenhuma imobiliária. Peça ao administrador '
        'o acesso a uma imobiliária antes de cadastrar compradores.'
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

        # Adicionar classes e placeholders
        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                elif isinstance(field.widget, forms.RadioSelect):
                    pass  # RadioSelect handled differently
                else:
                    field.widget.attrs['class'] = 'form-control'

        self._configurar_vinculo_imobiliaria()
        if 'estado' in self.fields:
            self.fields['estado'].choices = [('', 'Selecione')] + [c for c in self.fields['estado'].choices if c[0]]
        if 'estado_civil' in self.fields:
            self.fields['estado_civil'].choices = [('', 'Selecione')] + [c for c in self.fields['estado_civil'].choices if c[0]]
        if 'cep' in self.fields:
            self.fields['cep'].help_text = 'Com o CEP completo, rua, bairro, cidade e UF são preenchidos ao sair do campo.'
        if 'tipo_pessoa' in self.fields:
            self.fields['tipo_pessoa'].help_text = ''

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.form_class = 'comprador-form'
        self.helper.layout = Layout(
            # Legenda
            HTML('''
                <div class="legenda-campos">
                    <i class="fas fa-info-circle me-1"></i>
                    <span class="obrigatorio">* Campos obrigatórios</span>
                    <span class="ms-3 opcional">Os demais são opcionais</span>
                </div>
            '''),

            # Card: Tipo de Pessoa (Obrigatorio)
            HTML('''
                <div class="card mb-3 card-obrigatorio border-primary">
                    <div class="card-header bg-primary text-white py-2">
                        <i class="fas fa-user-tag me-2"></i><strong>Tipo de cadastro</strong>
                    </div>
                    <div class="card-body py-3">
                        <div class="d-flex justify-content-center gap-4">
            '''),
            Field('tipo_pessoa', template='core/widgets/radio_inline.html'),
            HTML('''
                        </div>
                    </div>
                </div>
            '''),

            # Card: Identificação (obrigatório; campos dinâmicos PF/PJ)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-id-card me-2"></i><strong id="titulo-identificacao">Dados pessoais</strong>
                    </div>
                    <div class="card-body py-3">
            '''),

            # Nome/Razao Social (sempre visivel, label muda)
            Row(
                Column(Field('nome', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-12'),
            ),

            # Campos especificos PF
            Div(
                Row(
                    Column(Field('cpf', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
                    Column(Field('rg', wrapper_class='mb-2'), css_class='col-md-4'),
                    Column(Field('data_nascimento', wrapper_class='mb-2'), css_class='col-md-4'),
                ),
                Row(
                    Column(Field('estado_civil', wrapper_class='mb-2'), css_class='col-md-6'),
                    Column(Field('profissao', wrapper_class='mb-2'), css_class='col-md-6'),
                ),
                css_id='campos-pf'
            ),

            # Campos especificos PJ
            Div(
                Row(
                    Column(Field('cnpj', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                    Column(Field('nome_fantasia', wrapper_class='mb-2'), css_class='col-md-6'),
                ),
                Row(
                    Column(Field('inscricao_estadual', wrapper_class='mb-2'), css_class='col-md-6'),
                    Column(Field('inscricao_municipal', wrapper_class='mb-2'), css_class='col-md-6'),
                ),
                HTML('<hr class="my-2">'),
                Row(
                    Column(Field('responsavel_legal', wrapper_class='mb-2'), css_class='col-md-8'),
                    Column(Field('responsavel_cpf', wrapper_class='mb-2'), css_class='col-md-4'),
                ),
                css_id='campos-pj',
                style='display:none;'
            ),

            HTML('</div></div>'),

            # Card: Endereco (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-map-marker-alt me-2"></i><strong>Endereço</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('cep', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('logradouro', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('numero', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('complemento', wrapper_class='mb-2'), css_class='col-md-2'),
            ),
            Row(
                Column(Field('bairro', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('cidade', wrapper_class='mb-2'), css_class='col-md-5'),
                Column(Field('estado', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('</div></div>'),

            # Card: Contato + Notificacoes (lado a lado) - Opcionais
            HTML('<div class="row align-items-stretch mb-3">'),

            # Contato
            HTML('''
                <div class="col-md-7">
                    <div class="card mb-3 h-100 card-opcional">
                        <div class="card-header py-2">
                            <i class="fas fa-phone me-2"></i><strong>Contato</strong>
                        </div>
                        <div class="card-body py-3">
            '''),
            Row(
                Column(Field('telefone', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('celular', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            Field('email', wrapper_class='mb-2'),
            HTML('</div></div></div>'),

            # Notificacoes
            HTML('''
                <div class="col-md-5">
                    <div class="card mb-3 h-100 card-opcional">
                        <div class="card-header py-2">
                            <i class="fas fa-bell me-2"></i><strong>Notificações</strong>
                            {% include "components/ajuda.html" with rotulo="Notificações" texto="Avisos de boleto e cobrança. O e-mail vai para o e-mail informado em Contato; o WhatsApp, para o celular; o SMS, para o celular ou, sem ele, para o telefone." id="ajuda-notificacoes" %}
                        </div>
                        <div class="card-body py-3 d-flex flex-column justify-content-center">
                            <div class="d-flex justify-content-around">
            '''),
            Div(
                Field('notificar_email'),
                css_class='form-check'
            ),
            Div(
                Field('notificar_sms'),
                css_class='form-check'
            ),
            Div(
                Field('notificar_whatsapp'),
                css_class='form-check'
            ),
            HTML('</div></div></div></div>'),

            HTML('</div>'),  # Fecha row

            # Card: Conjuge (apenas PF) - Opcional
            Div(
                HTML('''
                    <div class="card mb-3 card-opcional">
                        <div class="card-header py-2">
                            <i class="fas fa-ring me-2"></i><strong>Cônjuge</strong>
                        </div>
                        <div class="card-body py-3">
                '''),
                Row(
                    Column(Field('conjuge_nome', wrapper_class='mb-2'), css_class='col-md-6'),
                    Column(Field('conjuge_cpf', wrapper_class='mb-2'), css_class='col-md-3'),
                    Column(Field('conjuge_rg', wrapper_class='mb-2'), css_class='col-md-3'),
                ),
                HTML('</div></div>'),
                css_id='card-conjuge'
            ),

            # Card: Observacoes (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-sticky-note me-2"></i><strong>Observações</strong>
                    </div>
                    <div class="card-body py-2">
            '''),
            Field('observacoes', wrapper_class='mb-0 sem-rotulo'),
            HTML('</div></div>'),

            # Botões
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'core:listar_compradores' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar Comprador
                    </button>
                </div>
            ''')
        )

        if 'imobiliarias_vinculo' in self.fields:
            # D17: escolha das imobiliárias do cadastro (logo após a legenda).
            self.helper.layout.insert(1, Div(
                HTML('''
                    <div class="card mb-3 card-obrigatorio">
                        <div class="card-header py-2">
                            <i class="fas fa-building me-2"></i><strong>Imobiliária</strong>
                        </div>
                        <div class="card-body py-3">
                '''),
                Field('imobiliarias_vinculo', wrapper_class='mb-0'),
                HTML('</div></div>'),
            ))

    def clean(self):
        cleaned_data = super().clean()
        # CPF (PF) / CNPJ (PJ) obrigatórios: validados em Comprador.clean(), que o
        # formulário já executa — repetir aqui mostrava a mensagem duas vezes (UX30).

        if self._sem_imobiliaria:
            raise ValidationError(self.MSG_SEM_IMOBILIARIA)

        return cleaned_data

    # ------------------------------------------------------------------
    # D17: vínculo cadastral com a(s) imobiliária(s) do operador
    # ------------------------------------------------------------------
    def _configurar_vinculo_imobiliaria(self):
        """No cadastro: uma imobiliária no escopo → vínculo automático; várias
        → campo de escolha limitado ao escopo; nenhuma (usuário comum) → o
        cadastro é recusado. O superusuário escolhe livremente (opcional; D30).
        Na edição o vínculo não muda por aqui."""
        from .models import get_imobiliarias_usuario, usuario_tem_permissao_total

        self._imobs_auto = []
        self._sem_imobiliaria = False
        criando = not (self.instance and self.instance.pk)
        if not criando or self.user is None:
            return

        imobs = get_imobiliarias_usuario(self.user).order_by('nome')
        total = usuario_tem_permissao_total(self.user)
        lista = list(imobs)
        if not total and len(lista) == 1:
            self._imobs_auto = lista
            return
        if not total and not lista:
            self._sem_imobiliaria = True
            return
        if not lista:
            return
        self.fields['imobiliarias_vinculo'] = forms.ModelMultipleChoiceField(
            queryset=imobs,
            required=not total,
            widget=forms.CheckboxSelectMultiple,
            label='Imobiliárias do cadastro',
            help_text=('Imobiliárias que poderão consultar este comprador.'
                       if not total else
                       'Opcional. Sem imobiliária, o comprador só aparece para a administração.'),
            error_messages={'required': 'Escolha ao menos uma imobiliária para o comprador.'},
        )

    def imobiliarias_para_vincular(self):
        if 'imobiliarias_vinculo' in self.fields:
            return list(self.cleaned_data.get('imobiliarias_vinculo') or [])
        return list(self._imobs_auto)

    def _vincular_imobiliarias(self, comprador):
        from .models import CompradorImobiliaria, vincular_comprador_imobiliaria
        for imob in self.imobiliarias_para_vincular():
            vincular_comprador_imobiliaria(comprador, imob, origem=CompradorImobiliaria.ORIGEM_CADASTRO)

    def save(self, commit=True):
        obj = super().save(commit=commit)
        if commit:
            self._vincular_imobiliarias(obj)
        else:
            save_m2m_original = self.save_m2m

            def save_m2m():
                save_m2m_original()
                self._vincular_imobiliarias(self.instance)
            self.save_m2m = save_m2m
        return obj


class ImovelForm(forms.ModelForm):
    """Formulário para cadastro de Imóvel com georreferenciamento"""

    class Meta:
        model = Imovel
        fields = [
            'imobiliaria', 'tipo', 'identificacao', 'loteamento',
            # D36: quadra, lote e complemento do lote (desmembramento)
            'quadra', 'lote', 'complemento_lote',
            # Endereço estruturado
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            # Georreferenciamento
            'latitude', 'longitude',
            # Dados do imóvel
            'area', 'valor',
            # Documentação
            'matricula', 'inscricao_municipal',
            # Outros
            'observacoes', 'disponivel'
        ]
        labels = {
            # unidade já aparece no campo (m² / R$): rótulo curto
            'area': 'Área',
            'valor': 'Valor',
        }
        widgets = {
            'identificacao': forms.TextInput(attrs={'placeholder': 'Ex.: Quadra A – Lote 13'}),
            'loteamento': forms.TextInput(attrs={'placeholder': 'Ex.: Residencial Jardim das Flores'}),
            'quadra': forms.TextInput(attrs={'placeholder': 'Ex.: 03-B'}),
            'lote': forms.TextInput(attrs={'placeholder': 'Ex.: 12-A'}),
            'complemento_lote': forms.TextInput(attrs={'placeholder': 'Ex.: parte A'}),
            'complemento': forms.TextInput(attrs={'placeholder': 'Ex.: Casa 2'}),
            'matricula': forms.TextInput(attrs={'placeholder': 'Ex.: 12.345'}),
            'observacoes': forms.Textarea(attrs={'rows': 2, 'aria-label': 'Observações'}),
            'cep': forms.TextInput(attrs={
                'placeholder': '00000-000',
                'data-viacep': 'true',
                'class': 'form-control cep-input',
                'maxlength': '9'
            }),
            'latitude': forms.NumberInput(attrs={
                'step': '0.0000001',
                'placeholder': '-23.5505199',
                'id': 'id_latitude'
            }),
            'longitude': forms.NumberInput(attrs={
                'step': '0.0000001',
                'placeholder': '-46.6333094',
                'id': 'id_longitude'
            }),
            # o prefixo "R$" fica fora do campo; a máscara decimal não repete o símbolo
            'valor': forms.TextInput(attrs={'data-mask': 'decimal', 'placeholder': '0,00', 'inputmode': 'decimal'}),
            'area': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'placeholder': 'Ex.: 360', 'inputmode': 'decimal'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'imobiliaria' in self.fields:
            self.fields['imobiliaria'].empty_label = 'Selecione'
        if 'estado' in self.fields:
            self.fields['estado'].choices = [('', 'Selecione')] + [c for c in self.fields['estado'].choices if c[0]]
        if 'cep' in self.fields:
            self.fields['cep'].help_text = 'Com o CEP completo, rua, bairro, cidade e UF são preenchidos ao sair do campo.'

        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.form_id = 'imovel-form'
        self.helper.layout = Layout(
            # Legenda
            HTML('''
                <div class="legenda-campos">
                    <i class="fas fa-info-circle me-1"></i>
                    <span class="obrigatorio">* Campos obrigatórios</span>
                    <span class="ms-3 opcional">Os demais são opcionais</span>
                </div>
            '''),

            # Card: Informações básicas (obrigatório)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-home me-2"></i><strong>Informações básicas</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('imobiliaria', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                Column(Field('tipo', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
            ),
            Row(
                Column(Field('identificacao', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                Column(Field('loteamento', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            # D36: quadra, lote e complemento do lote como campos próprios
            # (o complemento do endereço fica no card de endereço).
            Row(
                Column(Field('quadra', wrapper_class='mb-2'), css_class='col-6 col-md-3'),
                Column(Field('lote', wrapper_class='mb-2'), css_class='col-6 col-md-3'),
                Column(Field('complemento_lote', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            HTML('</div></div>'),

            # Card: Endereco (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-map-marker-alt me-2"></i><strong>Endereço</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('cep', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('logradouro', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('numero', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('complemento', wrapper_class='mb-2'), css_class='col-md-2'),
            ),
            Row(
                Column(Field('bairro', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('cidade', wrapper_class='mb-2'), css_class='col-md-5'),
                Column(Field('estado', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('</div></div>'),

            # Card: Geolocalizacao (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional border-success">
                    <div class="card-header py-2 bg-success text-white">
                        <i class="fas fa-map-marked-alt me-2"></i><strong>Localização no mapa</strong>
                    </div>
                    <div class="card-body py-3">
                        <!-- Linha 1: Endereco -> Coordenadas -->
                        <div class="row mb-2">
                            <div class="col-12">
                                <div class="mapa-passo">
                                    <strong>Do endereço para o mapa</strong>
                                    {% include "components/ajuda.html" with rotulo="Do endereço para o mapa" texto="Busque um endereço ou use o endereço preenchido acima para posicionar o marcador. Útil também em zona rural sem CEP." id="ajuda-endereco-mapa" %}
                                </div>
                                <div class="input-group">
                                    <input type="text" id="busca-endereco" class="form-control" placeholder="Buscar endereço no mapa" aria-label="Buscar endereço no mapa">
                                    <button type="button" id="btn-buscar-endereco" class="btn btn-outline-success">
                                        <i class="fas fa-search"></i> Buscar
                                    </button>
                                    <button type="button" id="btn-usar-endereco" class="btn btn-primary" title="Usar o endereço preenchido acima">
                                        <i class="fas fa-map-pin"></i> Usar endereço do formulário
                                    </button>
                                </div>
                            </div>
                        </div>

                        <!-- Mapa -->
                        <div id="map" style="height: 350px; border-radius: 8px; border: 2px solid #27ae60;"></div>

                        <!-- Linha 2: Coordenadas -> Endereco -->
                        <div class="row mt-3">
                            <div class="col-12">
                                <div class="mapa-passo">
                                    <strong>Do mapa para o endereço</strong>
                                    {% include "components/ajuda.html" with rotulo="Do mapa para o endereço" texto="Clique no mapa ou use o GPS do aparelho para marcar o ponto; depois, Preencher endereço completa os campos de endereço a partir das coordenadas." id="ajuda-mapa-endereco" %}
                                </div>
                                <div class="btn-group w-100" role="group">
                                    <button type="button" id="btn-minha-localizacao" class="btn btn-outline-info" title="Usar o GPS do aparelho">
                                        <i class="fas fa-crosshairs"></i> Usar meu GPS
                                    </button>
                                    <button type="button" id="btn-abrir-google-maps" class="btn btn-outline-secondary" title="Abrir o Google Maps para buscar coordenadas">
                                        <i class="fab fa-google"></i> Abrir Google Maps
                                    </button>
                                    <button type="button" id="btn-preencher-endereco" class="btn btn-success" title="Preencher o endereço a partir das coordenadas">
                                        <i class="fas fa-map-signs"></i> Preencher endereço
                                    </button>
                                </div>
                            </div>
                        </div>

                        <!-- Campo para colar coordenadas -->
                        <div class="mt-3">
                            <div class="rotulo-com-ajuda">
                                <label for="colar-coordenadas" class="form-label">Colar coordenadas</label>
                                {% include "components/ajuda.html" with rotulo="Colar coordenadas" texto="No Google Maps, clique com o botão direito no ponto e copie as coordenadas; cole aqui para preencher latitude e longitude." id="ajuda-colar-coordenadas" %}
                            </div>
                            <input type="text" id="colar-coordenadas" class="form-control" placeholder="Ex.: -15.7801, -47.9292">
                        </div>

                        <!-- Campos de coordenadas -->
                        <div class="row mt-3">
            '''),
            Row(
                Column(Field('latitude', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('longitude', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            HTML('</div></div></div>'),

            # Card: Dados do imóvel (área obrigatória)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-ruler-combined me-2"></i><strong>Dados do imóvel</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(AppendedText('area', 'm²', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-4'),
                Column(PrependedText('valor', 'R$', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(
                    Div(Field('disponivel'), css_class='form-check campo-disponivel'),
                    css_class='col-md-4'
                ),
            ),
            HTML('</div></div>'),

            # Card: Documentação (opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-file-alt me-2"></i><strong>Documentação</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('matricula', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('inscricao_municipal', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            HTML('</div></div>'),

            # Card: Observações (opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-sticky-note me-2"></i><strong>Observações</strong>
                    </div>
                    <div class="card-body py-2">
            '''),
            Field('observacoes', wrapper_class='mb-0 sem-rotulo'),
            HTML('</div></div>'),

            # Botões
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'core:listar_imoveis' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar Imóvel
                    </button>
                </div>
            ''')
        )

    def clean(self):
        """D36: não deixa cadastrar o mesmo lote duas vezes no mesmo loteamento.

        Duplicado = outro imóvel ativo da mesma imobiliária, com o mesmo
        loteamento (sem diferenciar maiúsculas/espaços), a mesma quadra e o
        mesmo lote (sem diferenciar maiúsculas nem zeros à esquerda: '09' = '9')
        e o mesmo complemento do lote. Desmembramento: o mesmo lote com
        complemento do lote diferente ("A", "B", "parte A") é permitido. O
        complemento do endereço (casa, apartamento) não conta. Só vale quando quadra e
        lote estão preenchidos; validação no formulário (não no banco) porque
        os dados antigos podem já ter repetições.
        """
        from core.quadra_lote import normalizar_codigo, normalizar_complemento
        dados = super().clean()
        imobiliaria = dados.get('imobiliaria')
        quadra = (dados.get('quadra') or '').strip()
        lote = (dados.get('lote') or '').strip()
        if not (imobiliaria and quadra and lote):
            return dados
        loteamento = ' '.join((dados.get('loteamento') or '').split())
        chave = (normalizar_codigo(quadra), normalizar_codigo(lote),
                 normalizar_complemento(dados.get('complemento_lote')))
        candidatos = (Imovel.objects.filter(imobiliaria=imobiliaria, ativo=True,
                                            loteamento__iexact=loteamento)
                      .exclude(quadra='').exclude(lote=''))
        if self.instance.pk:
            candidatos = candidatos.exclude(pk=self.instance.pk)
        for outro in candidatos.only('pk', 'identificacao', 'quadra', 'lote', 'complemento_lote'):
            if (normalizar_codigo(outro.quadra), normalizar_codigo(outro.lote),
                    normalizar_complemento(outro.complemento_lote)) == chave:
                self.add_error('lote', (
                    f'Já existe um imóvel com quadra {outro.quadra} e lote '
                    f'{outro.lote_com_complemento} neste loteamento ({outro.identificacao}). '
                    'Se for desmembramento, informe um complemento do lote diferente '
                    '(ex.: A, B).'
                ))
                break
        return dados


_CODIGO_LOTE_RE = r'^[0-9A-Za-z]{1,10}(-[0-9A-Za-z]{1,10})?$'
_CODIGO_LOTE_ERRO = 'Use só letras e números, com hífen opcional (ex.: 12-A).'


class ImovelFiltroForm(forms.Form):
    """HU-22 (revisão de UX): filtros do mapa e da lista de imóveis.

    Aplicados no servidor sobre a mesma consulta para as duas visões, de modo
    que identificadores e quantidades do mapa e da lista sempre coincidam.
    Os valores ficam na URL (GET), então trocar de visão ou de página não os perde.
    """
    SITUACAO_CHOICES = [('', 'Todas'), ('true', 'Disponível'), ('false', 'Vendido')]
    LOCALIZACAO_CHOICES = [
        ('', 'Todos'), ('com', 'Com localização no mapa'), ('sem', 'Sem localização no mapa'),
    ]
    search = forms.CharField(label='Buscar', required=False, max_length=100)
    imobiliaria = forms.ModelChoiceField(
        label='Imobiliária', queryset=Imobiliaria.objects.none(), required=False,
        empty_label='Todas as imobiliárias',
        error_messages={'invalid_choice': 'Imobiliária fora do seu acesso.'},
    )
    loteamento = forms.ChoiceField(label='Loteamento', required=False, choices=())
    disponivel = forms.ChoiceField(label='Situação', required=False, choices=SITUACAO_CHOICES)
    quadra = forms.RegexField(
        label='Quadra', regex=_CODIGO_LOTE_RE, required=False, max_length=21,
        error_messages={'invalid': _CODIGO_LOTE_ERRO},
    )
    lote = forms.RegexField(
        label='Lote', regex=_CODIGO_LOTE_RE, required=False, max_length=21,
        error_messages={'invalid': _CODIGO_LOTE_ERRO},
    )
    QUADRA_LOTE_CHOICES = [('', 'Todos'), ('revisar', 'A revisar')]
    quadra_lote = forms.ChoiceField(
        label='Quadra e lote', required=False, choices=QUADRA_LOTE_CHOICES,
    )
    area_min = forms.DecimalField(label='Área mínima (m²)', required=False, min_value=0, decimal_places=2)
    area_max = forms.DecimalField(label='Área máxima (m²)', required=False, min_value=0, decimal_places=2)
    valor_min = forms.DecimalField(label='Preço mínimo (R$)', required=False, min_value=0, decimal_places=2)
    valor_max = forms.DecimalField(label='Preço máximo (R$)', required=False, min_value=0, decimal_places=2)
    localizacao = forms.ChoiceField(label='Localização', required=False, choices=LOCALIZACAO_CHOICES)

    def __init__(self, *args, imobiliarias=None, loteamentos=(), **kwargs):
        super().__init__(*args, **kwargs)
        if imobiliarias is not None:
            self.fields['imobiliaria'].queryset = imobiliarias
        self.fields['loteamento'].choices = [('', 'Todos os loteamentos')] + [
            (lot, lot) for lot in loteamentos
        ]

    def clean(self):
        dados = super().clean()
        for campo_min, campo_max, nome in (
            ('area_min', 'area_max', 'área'), ('valor_min', 'valor_max', 'preço'),
        ):
            vmin, vmax = dados.get(campo_min), dados.get(campo_max)
            if vmin is not None and vmax is not None and vmin > vmax:
                self.add_error(campo_max, f'O {nome} máximo deve ser maior ou igual ao mínimo.')
        return dados

    @staticmethod
    def _regex_codigo(prefixos, codigo):
        """Regex (case-insensitive) que acha 'Quadra A', 'Qd. 02', 'Lote 13', 'Lt 5'
        dentro da identificação. Zeros à esquerda são ignorados ('05' = '5')."""
        codigo = codigo.lstrip('0') or '0'
        return (r'(^|[^0-9a-z])(' + '|'.join(prefixos) + r')\.?\s*0*'
                + re.escape(codigo) + r'([^0-9a-z]|$)')

    @staticmethod
    def _regex_campo(codigo):
        """Regex (case-insensitive) do valor exato do campo quadra/lote,
        ignorando zeros à esquerda ('05' = '5')."""
        codigo = codigo.lstrip('0') or '0'
        return r'^\s*0*' + re.escape(codigo) + r'\s*$'

    def filtrar(self, queryset):
        """Aplica os filtros válidos ao queryset (já limitado ao escopo do usuário)."""
        from django.db.models import Q
        # Campo inválido sai de cleaned_data: aplica só os filtros válidos.
        self.is_valid()
        dados = self.cleaned_data
        for termo in (dados.get('search') or '').split():
            queryset = queryset.filter(
                Q(identificacao__icontains=termo) | Q(loteamento__icontains=termo)
                | Q(cidade__icontains=termo) | Q(bairro__icontains=termo)
            )
        if dados.get('imobiliaria'):
            queryset = queryset.filter(imobiliaria=dados['imobiliaria'])
        if dados.get('loteamento'):
            queryset = queryset.filter(loteamento=dados['loteamento'])
        if dados.get('disponivel'):
            queryset = queryset.filter(disponivel=(dados['disponivel'] == 'true'))
        # D36: quadra/lote pelo campo próprio (sem diferenciar maiúsculas nem
        # zeros à esquerda); imóvel ainda sem o campo preenchido cai na busca
        # pela identificação antiga.
        if dados.get('quadra'):
            queryset = queryset.filter(
                Q(quadra__iregex=self._regex_campo(dados['quadra']))
                | Q(quadra='', identificacao__iregex=self._regex_codigo(
                    ('quadra', 'qd', 'q'), dados['quadra'])))
        if dados.get('lote'):
            cond_lote = (
                Q(lote__iregex=self._regex_campo(dados['lote']))
                | Q(lote='', identificacao__iregex=self._regex_codigo(
                    ('lote', 'lt', 'l'), dados['lote'])))
            # D36 (rev. 2): "12-A" também acha o lote 12 com complemento do lote "A".
            base, _, sufixo = dados['lote'].partition('-')
            if sufixo:
                cond_lote |= Q(lote__iregex=self._regex_campo(base),
                               complemento_lote__iexact=sufixo)
            queryset = queryset.filter(cond_lote)
        if dados.get('quadra_lote') == 'revisar':
            queryset = queryset.filter(Imovel.q_quadra_lote_a_revisar())
        if dados.get('area_min') is not None:
            queryset = queryset.filter(area__gte=dados['area_min'])
        if dados.get('area_max') is not None:
            queryset = queryset.filter(area__lte=dados['area_max'])
        if dados.get('valor_min') is not None:
            queryset = queryset.filter(valor__gte=dados['valor_min'])
        if dados.get('valor_max') is not None:
            queryset = queryset.filter(valor__lte=dados['valor_max'])
        if dados.get('localizacao') == 'com':
            queryset = queryset.filter(latitude__isnull=False, longitude__isnull=False)
        elif dados.get('localizacao') == 'sem':
            queryset = queryset.filter(Q(latitude__isnull=True) | Q(longitude__isnull=True))
        return queryset

    def filtros_ativos(self):
        """Descrição textual dos filtros aplicados (para leitura e conferência)."""
        self.is_valid()
        ativos = []
        for nome, campo in self.fields.items():
            valor = self.cleaned_data.get(nome)
            if valor in (None, ''):
                continue
            if isinstance(campo, forms.ChoiceField) and not isinstance(campo, forms.ModelChoiceField):
                valor = dict(campo.choices).get(valor, valor)
            elif isinstance(campo, forms.DecimalField):
                valor = number_format(valor, force_grouping=True)
            ativos.append(f'{campo.label}: {valor}')
        return ativos


class ImobiliariaForm(forms.ModelForm):
    """Formulário para cadastro de Imobiliária"""

    # Carnê é o MESMO método do Boleto (muda só o layout do PDF), por isso não
    # aparece como opção separada — é vinculado ao Boleto no clean().
    metodos_cobranca = forms.MultipleChoiceField(
        choices=[
            (v, 'Boleto / Carnê' if v == MetodoCobranca.BOLETO else l)
            for v, l in MetodoCobranca.choices if v != MetodoCobranca.CARNE
        ],
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Métodos de Cobrança Disponíveis',
        help_text='Marque os métodos que esta imobiliária oferece aos contratos.',
    )

    class Meta:
        model = Imobiliaria
        fields = [
            'contabilidade', 'nome', 'razao_social', 'cnpj', 'logo',
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            'telefone', 'email', 'responsavel_financeiro',
            'banco', 'agencia', 'conta', 'pix',
            # Identidade Visual (boletos Prawn ≥12.10.0)
            'cor_marca', 'rodape_contato', 'marca_dagua',
            # Configurações de Boleto
            'tipo_valor_multa', 'percentual_multa_padrao',
            'tipo_valor_juros', 'percentual_juros_padrao',
            'dias_para_encargos_padrao',
            'boleto_sem_valor', 'parcela_no_documento', 'campo_desconto_abatimento_pdf',
            'tipo_valor_desconto', 'percentual_desconto_padrao', 'dias_para_desconto_padrao',
            'tipo_valor_desconto2', 'desconto2_padrao', 'dias_para_desconto2_padrao',
            'tipo_valor_desconto3', 'desconto3_padrao', 'dias_para_desconto3_padrao',
            'instrucao_padrao', 'tipo_titulo', 'aceite',
            'metodos_cobranca', 'checkout_juros_por',
            'checkout_max_parcelas', 'checkout_valor_minimo_parcela',
        ]
        widgets = {
            'nome': forms.TextInput(attrs={'placeholder': 'Nome fantasia da imobiliária'}),
            'razao_social': forms.TextInput(attrs={'placeholder': 'Razão social completa'}),
            'cep': forms.TextInput(attrs={
                'placeholder': '00000-000',
                'data-viacep': 'true',
                'class': 'form-control cep-input mask-cep',
                'maxlength': '9'
            }),
            'cnpj': forms.TextInput(attrs={'placeholder': 'AA.BBB.000/0001-00', 'maxlength': '18', 'class': 'form-control mask-cnpj'}),
            'telefone': forms.TextInput(attrs={'placeholder': '(00) 0000-0000', 'class': 'form-control mask-phone'}),
            'percentual_multa_padrao': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_multa',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '2,00'
            }),
            'percentual_juros_padrao': forms.TextInput(attrs={
                'data-mask': 'pct4',
                'data-mask-switch': 'id_tipo_valor_juros',
                'data-mask-moeda': 'decimal4',
                'data-mask-pct': 'pct4',
                'placeholder': '0,0333'
            }),
            'percentual_desconto_padrao': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_desconto',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '0,00'
            }),
            'desconto2_padrao': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_desconto2',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '0,00'
            }),
            'desconto3_padrao': forms.TextInput(attrs={
                'data-mask': 'pct2',
                'data-mask-switch': 'id_tipo_valor_desconto3',
                'data-mask-moeda': 'moeda',
                'data-mask-pct': 'pct2',
                'placeholder': '0,00'
            }),
            'instrucao_padrao': forms.TextInput(attrs={'placeholder': 'Uma linha no espaço instrução ao caixa'}),
            'cor_marca': forms.TextInput(attrs={
                'placeholder': '1A4E8C',
                'maxlength': '6',
                'pattern': '[0-9A-Fa-f]{6}',
                'title': 'Hex RRGGBB sem # (ex: 1A4E8C)',
            }),
            'rodape_contato': forms.TextInput(attrs={
                'placeholder': 'Tel: (31) 3773-1234 | contato@empresa.com.br',
                'maxlength': '120',
            }),
            'marca_dagua': forms.TextInput(attrs={
                'placeholder': 'ANTIFRAUDE (opcional)',
                'maxlength': '60',
            }),
        }

    @property
    def metodos_por_provider_json(self):
        """Mapa {provider: [metodos]} para o front habilitar métodos por conta."""
        import json
        from core.models import metodos_por_provider_serializavel
        return json.dumps(metodos_por_provider_serializavel())

    @property
    def metodos_disponiveis_json(self):
        """Métodos já possíveis para a imobiliária editada (contas atuais)."""
        import json
        inst = getattr(self, 'instance', None)
        if inst and inst.pk:
            return json.dumps(sorted(inst.metodos_disponiveis()))
        return json.dumps([])

    def clean_metodos_cobranca(self):
        """
        Não permite habilitar método sem conta que o suporte (Banco/Provider).
        Carnê acompanha o Boleto (mesmo método, só muda o layout).
        """
        from core.models import MetodoCobranca
        selecionados = list(self.cleaned_data.get('metodos_cobranca') or [])
        # Boleto e Carnê são o mesmo método: guarda os dois juntos.
        if MetodoCobranca.BOLETO in selecionados and MetodoCobranca.CARNE not in selecionados:
            selecionados.append(MetodoCobranca.CARNE)
        inst = getattr(self, 'instance', None)
        if inst and inst.pk:
            disponiveis = inst.metodos_disponiveis()
            invalidos = [m for m in selecionados if m not in disponiveis]
            if invalidos:
                labels = dict(MetodoCobranca.choices)
                nomes = ', '.join(labels.get(m, m) for m in invalidos)
                raise forms.ValidationError(
                    f'Método(s) sem conta bancária compatível: {nomes}. '
                    f'Cadastre uma conta C6/Sicoob para habilitá-los.')
        return selecionados

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        self.helper.layout = Layout(
            # Legenda
            HTML('''
                <div class="legenda-campos">
                    <i class="fas fa-info-circle me-1"></i>
                    <span class="obrigatorio">* Campos obrigatorios</span>
                    <span class="ms-3 opcional">Demais campos sao opcionais</span>
                </div>
            '''),

            # Card: Informacoes da Empresa (Obrigatorio)
            HTML('''
                <div class="card mb-3 card-obrigatorio">
                    <div class="card-header py-2">
                        <i class="fas fa-building me-2"></i><strong>Informacoes da Empresa</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Field('contabilidade', wrapper_class='mb-2 campo-obrigatorio'),
            Row(
                Column(Field('nome', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                Column(Field('cnpj', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
            ),
            Field('razao_social', wrapper_class='mb-2'),
            HTML('</div></div>'),

            # Card: Endereco (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-map-marker-alt me-2"></i><strong>Endereco</strong>
                        <small class="text-muted ms-2">(CEP preenche automaticamente)</small>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('cep', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('logradouro', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('numero', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('complemento', wrapper_class='mb-2'), css_class='col-md-2'),
            ),
            Row(
                Column(Field('bairro', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('cidade', wrapper_class='mb-2'), css_class='col-md-5'),
                Column(Field('estado', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('</div></div>'),

            # Card: Contato (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-phone me-2"></i><strong>Contato</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('telefone', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('email', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('responsavel_financeiro', wrapper_class='mb-2'), css_class='col-md-4'),
            ),
            HTML('</div></div>'),

            # Card: Dados Bancarios (Legacy - para referencia) - Opcional
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-university me-2"></i><strong>Dados Bancarios (Referencia)</strong>
                        <small class="text-muted ms-2">(Use "Contas Bancarias" abaixo para gerenciar)</small>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('banco', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('agencia', wrapper_class='mb-2'), css_class='col-md-2'),
                Column(Field('conta', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('pix', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('</div></div>'),

            # Card: Identidade Visual (Boleto Prawn ≥12.10.0)
            HTML('''
                <div class="card mb-3 card-opcional">
                    <div class="card-header py-2">
                        <i class="fas fa-palette me-2"></i><strong>Identidade Visual do Boleto</strong>
                        <small class="text-muted ms-2">(Logo, cor e rodapé nos boletos Prawn)</small>
                    </div>
                    <div class="card-body py-3">
            '''),
            Row(
                Column(Field('logo', wrapper_class='mb-2'), css_class='col-md-12'),
            ),
            Row(
                Column(Field('cor_marca', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('rodape_contato', wrapper_class='mb-2'), css_class='col-md-9'),
            ),
            Field('marca_dagua', wrapper_class='mb-2'),
            HTML('</div></div>'),

            # Card: Configuracoes Padrao de Boleto (Opcional)
            HTML('''
                <div class="card mb-3 card-opcional border-info">
                    <div class="card-header py-2 bg-info text-white">
                        <i class="fas fa-barcode me-2"></i><strong>Configuracoes Padrao de Boleto</strong>
                    </div>
                    <div class="card-body py-3">
                        <h6 class="text-muted mb-3"><i class="fas fa-exclamation-circle me-1"></i>Multa</h6>
            '''),
            Row(
                Column(Field('tipo_valor_multa', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('percentual_multa_padrao', wrapper_class='mb-2'), css_class='col-md-9'),
            ),
            HTML('<hr><h6 class="text-muted mb-3"><i class="fas fa-percentage me-1"></i>Juros</h6>'),
            Row(
                Column(Field('tipo_valor_juros', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('percentual_juros_padrao', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('dias_para_encargos_padrao', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('<hr><h6 class="text-muted mb-3"><i class="fas fa-tags me-1"></i>Desconto 1</h6>'),
            Row(
                Column(Field('tipo_valor_desconto', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('percentual_desconto_padrao', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('dias_para_desconto_padrao', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('<h6 class="text-muted mb-3 mt-2"><i class="fas fa-tags me-1"></i>Desconto 2</h6>'),
            Row(
                Column(Field('tipo_valor_desconto2', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('desconto2_padrao', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('dias_para_desconto2_padrao', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('<h6 class="text-muted mb-3 mt-2"><i class="fas fa-tags me-1"></i>Desconto 3</h6>'),
            Row(
                Column(Field('tipo_valor_desconto3', wrapper_class='mb-2'), css_class='col-md-3'),
                Column(Field('desconto3_padrao', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('dias_para_desconto3_padrao', wrapper_class='mb-2'), css_class='col-md-3'),
            ),
            HTML('<hr><h6 class="text-muted mb-3"><i class="fas fa-file-invoice me-1"></i>Título e Instrução</h6>'),
            Row(
                Column(Field('tipo_titulo', wrapper_class='mb-2'), css_class='col-md-4'),
                Column(Field('instrucao_padrao', wrapper_class='mb-2'), css_class='col-md-8'),
            ),
            HTML('<hr><h6 class="text-muted mb-3"><i class="fas fa-hand-holding-usd me-1"></i>Métodos de Cobrança Disponíveis</h6>'),
            Row(
                Column(Field('metodos_cobranca'), css_class='col-md-8'),
                Column(Field('checkout_juros_por', wrapper_class='mb-2'), css_class='col-md-4'),
            ),
            HTML('<small class="text-muted d-block mb-2"><i class="fas fa-credit-card me-1"></i>Link de pagamento (cartão): limites do parcelamento</small>'),
            Row(
                Column(Field('checkout_max_parcelas', wrapper_class='mb-2'), css_class='col-md-6'),
                Column(Field('checkout_valor_minimo_parcela', wrapper_class='mb-2'), css_class='col-md-6'),
            ),
            HTML('<hr><h6 class="text-muted mb-3"><i class="fas fa-cog me-1"></i>Opções do Boleto</h6>'),
            Row(
                Column(
                    Div(Field('boleto_sem_valor'), css_class='form-check'),
                    css_class='col-md-4'
                ),
                Column(
                    Div(Field('parcela_no_documento'), css_class='form-check'),
                    css_class='col-md-4'
                ),
                Column(
                    Div(Field('campo_desconto_abatimento_pdf'), css_class='form-check'),
                    css_class='col-md-4'
                ),
            ),
            Row(
                Column(
                    Div(Field('aceite'), css_class='form-check'),
                    css_class='col-md-4'
                ),
            ),
            HTML('</div></div>'),

            # Botões
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'core:listar_imobiliarias' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2"></i>Salvar Imobiliária
                    </button>
                </div>
            ''')
        )


class ContaBancariaForm(forms.ModelForm):
    """
    Formulário para cadastro de Conta Bancária.
    Valida campos obrigatórios conforme requisitos de cada banco para BRCobranca.
    """

    # Configuração de campos por banco (conforme BRCobranca)
    CAMPOS_BANCO = {
        '001': {  # Banco do Brasil
            'nome': 'Banco do Brasil',
            'convenio_obrigatorio': True,
            'convenio_min': 4,
            'convenio_max': 8,
            'agencia_max': 4,
            'conta_max': 8,
            'carteira_max': 2,
            'carteira_padrao': '18',
            'campos_extras': [],
        },
        '033': {  # Santander
            'nome': 'Santander',
            'convenio_obrigatorio': True,
            'convenio_digitos': 7,
            'agencia_max': 4,
            'conta_max': 9,
            'nosso_numero_max': 7,
            'carteira_padrao': '102',
            'campos_extras': [],
        },
        '104': {  # Caixa Econômica Federal
            'nome': 'Caixa Econômica',
            'convenio_obrigatorio': True,
            'convenio_digitos': 6,
            'agencia_max': 4,
            'carteira_max': 1,
            'nosso_numero_max': 15,
            'carteira_padrao': '1',
            'campos_extras': ['emissao', 'codigo_beneficiario'],
            'emissao_obrigatorio': True,
            'emissao_digitos': 1,
            'codigo_beneficiario_obrigatorio': True,
        },
        '237': {  # Bradesco
            'nome': 'Bradesco',
            'convenio_obrigatorio': False,
            'agencia_max': 4,
            'conta_max': 7,
            'carteira_max': 2,
            'nosso_numero_max': 11,
            'carteira_padrao': '06',
            'campos_extras': [],
        },
        '341': {  # Itaú
            'nome': 'Itaú',
            'convenio_obrigatorio': False,
            'convenio_max': 5,
            'agencia_max': 4,
            'conta_max': 5,
            'nosso_numero_max': 8,
            'carteira_padrao': '175',
            'campos_extras': [],
        },
        '748': {  # Sicredi
            'nome': 'Sicredi',
            'convenio_obrigatorio': True,
            'convenio_max': 5,
            'agencia_max': 4,
            'conta_max': 5,
            'carteira_max': 1,
            'nosso_numero_max': 5,
            'carteira_padrao': '3',
            'campos_extras': ['posto', 'byte_idt'],
            'posto_obrigatorio': True,
            'posto_digitos': 2,
            'byte_idt_obrigatorio': True,
            'byte_idt_digitos': 1,
        },
        '756': {  # Sicoob
            'nome': 'Sicoob',
            'convenio_obrigatorio': True,
            'convenio_max': 7,
            'agencia_max': 4,
            'conta_max': 8,
            'nosso_numero_max': 7,
            'carteira_padrao': '1',
            'campos_extras': [],
        },
    }

    class Meta:
        model = ContaBancaria
        fields = [
            'banco', 'descricao', 'principal',
            'provider', 'tenant_id', 'account_config',
            'agencia', 'conta',
            'convenio', 'carteira', 'nosso_numero_atual', 'modalidade',
            'posto', 'byte_idt', 'emissao', 'codigo_beneficiario',
            'tipo_pix', 'chave_pix',
            'cobranca_registrada', 'prazo_baixa', 'prazo_protesto',
            'layout_cnab', 'numero_remessa_cnab_atual'
        ]
        widgets = {
            'banco': forms.Select(attrs={'class': 'form-select'}),
            'descricao': forms.TextInput(attrs={'placeholder': 'Ex: Conta Principal'}),
            'provider': forms.Select(attrs={'class': 'form-select'}),
            'tipo_pix': forms.Select(attrs={'class': 'form-select'}),
            'layout_cnab': forms.Select(attrs={'class': 'form-select'}),
        }
        help_texts = {
            'convenio': 'Código do convênio/beneficiário. Obrigatório para: BB, Santander, Caixa, Sicredi, Sicoob',
            'carteira': 'Número da carteira de cobrança. Se vazio, usa a carteira padrão do banco.',
            'agencia': 'Número da agência (apenas números)',
            'conta': 'Número da conta (apenas números)',
            'provider': (
                'Provedor de cobrança. Vazio = BRCobrança (fluxo CNAB padrão). '
                'C6/Sicoob ativam cobrança registrada via Boleto-API (integração ainda em validação).'
            ),
            'tenant_id': 'Identificador do tenant no Boleto-API. Obrigatório apenas para C6/Sicoob.',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # provider/tenant_id/account_config são opcionais no cadastro — vazio = BRCobrança
        if 'provider' in self.fields:
            self.fields['provider'].required = False
        if 'tenant_id' in self.fields:
            self.fields['tenant_id'].required = False
        if 'account_config' in self.fields:
            self.fields['account_config'].required = False
        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'

    def clean(self):
        """Validação customizada baseada no banco selecionado"""
        cleaned_data = super().clean()
        banco = cleaned_data.get('banco')
        convenio = cleaned_data.get('convenio', '') or ''
        convenio = convenio.strip()
        agencia = cleaned_data.get('agencia', '') or ''
        agencia = agencia.strip()
        conta = cleaned_data.get('conta', '') or ''
        conta = conta.strip()
        carteira = cleaned_data.get('carteira', '') or ''
        carteira = carteira.strip()
        layout_cnab = cleaned_data.get('layout_cnab', '') or ''
        posto = cleaned_data.get('posto', '') or ''
        posto = posto.strip()
        byte_idt = cleaned_data.get('byte_idt', '') or ''
        byte_idt = byte_idt.strip()
        emissao = cleaned_data.get('emissao', '') or ''
        emissao = emissao.strip()
        codigo_beneficiario = cleaned_data.get('codigo_beneficiario', '') or ''
        codigo_beneficiario = codigo_beneficiario.strip()

        if banco and banco in self.CAMPOS_BANCO:
            config = self.CAMPOS_BANCO[banco]
            banco_nome = config.get('nome', banco)

            # Validar convênio obrigatório
            if config.get('convenio_obrigatorio') and not convenio:
                self.add_error('convenio', f'Convênio é obrigatório para {banco_nome}')

            # Validar tamanho do convênio
            if convenio:
                convenio_numeros = ''.join(filter(str.isdigit, convenio))
                if config.get('convenio_digitos') and len(convenio_numeros) != config['convenio_digitos']:
                    self.add_error(
                        'convenio',
                        f'Para {banco_nome}, o convênio deve ter exatamente {config["convenio_digitos"]} dígitos')
                elif config.get('convenio_min') and len(convenio_numeros) < config['convenio_min']:
                    self.add_error(
                        'convenio',
                        f'Para {banco_nome}, o convênio deve ter entre {config["convenio_min"]} e {config["convenio_max"]} dígitos')
                elif config.get('convenio_max') and len(convenio_numeros) > config['convenio_max']:
                    self.add_error(
                        'convenio',
                        f'Para {banco_nome}, o convênio deve ter no máximo {config["convenio_max"]} dígitos')

            # Sicredi: posto e byte_idt obrigatórios
            if config.get('posto_obrigatorio') and not posto:
                self.add_error('posto', f'Posto é obrigatório para {banco_nome}')
            if posto and config.get('posto_digitos'):
                posto_nums = ''.join(filter(str.isdigit, posto))
                if len(posto_nums) != config['posto_digitos']:
                    self.add_error(
                        'posto',
                        f'Para {banco_nome}, o posto deve ter exatamente {config["posto_digitos"]} dígitos')

            if config.get('byte_idt_obrigatorio') and not byte_idt:
                self.add_error('byte_idt', f'Byte IDT é obrigatório para {banco_nome}')
            if byte_idt and config.get('byte_idt_digitos'):
                if len(byte_idt) != config['byte_idt_digitos']:
                    self.add_error(
                        'byte_idt',
                        f'Para {banco_nome}, o Byte IDT deve ter exatamente {config["byte_idt_digitos"]} caractere')

            # Caixa: emissao e codigo_beneficiario obrigatórios
            if config.get('emissao_obrigatorio') and not emissao:
                self.add_error('emissao', f'Tipo de Emissão é obrigatório para {banco_nome}')
            if emissao and config.get('emissao_digitos'):
                if len(emissao) != config['emissao_digitos']:
                    self.add_error(
                        'emissao',
                        f'Para {banco_nome}, o tipo de emissão deve ter exatamente {config["emissao_digitos"]} dígito')

            if config.get('codigo_beneficiario_obrigatorio') and not codigo_beneficiario:
                self.add_error('codigo_beneficiario', f'Código do Beneficiário é obrigatório para {banco_nome}')

        # Validação de tamanho de agência/conta/carteira por banco — fonte única
        # em financeiro.services.bancos (mesma tabela do BRCobrança usada na geração).
        if banco:
            from financeiro.services import bancos as _bancos
            erros_campos = _bancos.validar_campos_conta(
                banco, agencia=agencia, conta=conta, carteira=carteira,
            )
            for campo, mensagem in erros_campos.items():
                self.add_error(campo, mensagem)

            # Layout CNAB e banco: só valem para o motor offline (provider vazio = pyCobrança)
            _prov = (cleaned_data.get('provider') or '').strip() or 'pycobranca'
            if _prov in ('pycobranca', 'brcobranca'):
                erro_layout = _bancos.validar_layout_cnab(banco, layout_cnab)
                if erro_layout:
                    self.add_error('layout_cnab', erro_layout)
            erro_banco = _bancos.validar_banco_offline(banco, _prov)
            if erro_banco:
                self.add_error('banco', erro_banco)
            erro_prov = _bancos.validar_provider_banco(banco, _prov)
            if erro_prov:
                self.add_error('provider', erro_prov)

        # Provider: vazio = BRCobrança (fluxo CNAB padrão, sem dependência do gateway).
        # A integração C6/Sicoob via Boleto-API ainda está em validação — não é o default.
        from core.models import ProviderBoleto
        provider = (cleaned_data.get('provider') or '').strip()
        if not provider:
            provider = ProviderBoleto.PYCOBRANCA
            cleaned_data['provider'] = provider

        # C6/Sicoob exigem tenant_id para resolver as credenciais no Boleto-API
        if provider in ('c6', 'sicoob'):
            tenant_id = (cleaned_data.get('tenant_id') or '').strip()
            if not tenant_id:
                self.add_error(
                    'tenant_id',
                    'Tenant ID é obrigatório quando o provedor é C6 ou Sicoob '
                    '(identifica as credenciais no Boleto-API).',
                )

        return cleaned_data


class AcessoUsuarioForm(forms.ModelForm):
    """Formulário para gerenciar Acessos de Usuários"""

    class Meta:
        model = AcessoUsuario
        fields = ['usuario', 'contabilidade', 'imobiliaria', 'pode_editar', 'pode_excluir',
                  'pode_atender_whatsapp']
        widgets = {
            'usuario': forms.Select(attrs={'class': 'form-select'}),
            'contabilidade': forms.Select(attrs={'class': 'form-select'}),
            'imobiliaria': forms.Select(attrs={'class': 'form-select'}),
        }

    def __init__(self, *args, cadastrador=None, **kwargs):
        super().__init__(*args, **kwargs)
        User = get_user_model()
        self.cadastrador = cadastrador
        # HU-28 RN-2: um gestor só concede acesso ao que ele mesmo acessa.
        # Só o superusuário segue vendo tudo (usuario_tem_permissao_total — D30).
        from .models import (usuario_tem_permissao_total, usuarios_elegiveis_para_acesso,
                             get_contabilidades_usuario, get_imobiliarias_usuario)
        # D12: só usuários internos ativos do escopo (sem comprador do portal;
        # superusuário só para a administração global). Como é o queryset do
        # campo, a regra vale também no servidor: id fora dela é recusado.
        if cadastrador is not None:
            usuarios = usuarios_elegiveis_para_acesso(cadastrador)
        else:
            usuarios = User.objects.filter(is_active=True, acesso_comprador__isnull=True)
        # Edição de um acesso existente: o próprio usuário do acesso continua
        # válido mesmo desativado (só ele; as demais restrições — escopo,
        # comprador, D30 — seguem valendo).
        usuario_atual_id = self.instance.usuario_id if self.instance.pk else None
        if usuario_atual_id and not usuarios.filter(pk=usuario_atual_id).exists():
            from django.db.models import Q
            permitido = User.objects.filter(pk=usuario_atual_id, acesso_comprador__isnull=True)
            if cadastrador is not None and not usuario_tem_permissao_total(cadastrador):
                # D30: administrador local nunca alcança staff/superusuário, e
                # só edita acesso de imobiliária do próprio escopo.
                permitido = permitido.filter(is_superuser=False, is_staff=False)
                if not get_imobiliarias_usuario(cadastrador).filter(
                        pk=self.instance.imobiliaria_id).exists():
                    permitido = permitido.none()
            if permitido.exists():
                usuarios = User.objects.filter(
                    Q(pk__in=usuarios.values('pk')) | Q(pk=usuario_atual_id))
        self.fields['usuario'].queryset = usuarios.order_by('username')
        self.fields['usuario'].label_from_instance = self._rotulo_usuario
        # UX33: rótulos curtos e listas com "Selecione"
        for nome, rotulo in (('usuario', 'Usuário'), ('contabilidade', 'Contabilidade'),
                             ('imobiliaria', 'Imobiliária'), ('pode_editar', 'Editar'),
                             ('pode_excluir', 'Excluir'),
                             ('pode_atender_whatsapp', 'Atender no WhatsApp')):
            self.fields[nome].label = rotulo
        for nome in ('usuario', 'contabilidade', 'imobiliaria'):
            self.fields[nome].empty_label = 'Selecione'
        self.fields['pode_editar'].help_text = 'Pode criar e alterar registros desta imobiliária.'
        self.fields['pode_excluir'].help_text = 'Pode apagar registros desta imobiliária.'
        if cadastrador is not None and not usuario_tem_permissao_total(cadastrador):
            self._conts = get_contabilidades_usuario(cadastrador)
            self._imobs = get_imobiliarias_usuario(cadastrador)
            self.fields['contabilidade'].queryset = self._conts.order_by('nome')
            self.fields['imobiliaria'].queryset = self._imobs.order_by('nome')
        else:
            self._conts = self._imobs = None
            self.fields['contabilidade'].queryset = Contabilidade.objects.filter(ativo=True).order_by('nome')
            self.fields['imobiliaria'].queryset = Imobiliaria.objects.filter(ativo=True).order_by('nome')

        for field_name, field in self.fields.items():
            if 'class' not in field.widget.attrs:
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['class'] = 'form-select'
                elif isinstance(field.widget, forms.CheckboxInput):
                    field.widget.attrs['class'] = 'form-check-input'
                else:
                    field.widget.attrs['class'] = 'form-control'

        self.helper = FormHelper()
        self.helper.form_method = 'post'
        # o template já tem o <form> (com o csrf): sem isto o Crispy abria outro dentro dele
        self.helper.form_tag = False
        self.helper.layout = Layout(
            # Card: Acesso
            HTML('''
                <div class="card mb-3">
                    <div class="card-header py-2">
                        <i class="fas fa-key me-2" aria-hidden="true"></i><strong>Acesso autorizado</strong>
                    </div>
                    <div class="card-body py-3">
            '''),
            Field('usuario', wrapper_class='mb-3 campo-obrigatorio'),
            Row(
                Column(Field('contabilidade', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
                Column(Field('imobiliaria', wrapper_class='mb-2 campo-obrigatorio'), css_class='col-md-6'),
            ),
            HTML('<hr><h6 class="mb-3">Permissões nesta imobiliária</h6>'),
            Row(
                Column(
                    Div(Field('pode_editar'), css_class='form-check'),
                    css_class='col-md-6'
                ),
                Column(
                    Div(Field('pode_excluir'), css_class='form-check'),
                    css_class='col-md-6'
                ),
            ),
            Row(
                Column(
                    Div(Field('pode_atender_whatsapp'), css_class='form-check'),
                    css_class='col-md-6'
                ),
            ),
            HTML('</div></div>'),

            # Botões
            HTML('''
                <div class="d-flex justify-content-between align-items-center mt-4 pt-3 border-top">
                    <a href="{% url 'core:listar_acessos' %}" class="btn btn-outline-secondary">
                        <i class="fas fa-arrow-left me-2" aria-hidden="true"></i>Voltar
                    </a>
                    <button type="submit" class="btn btn-primary btn-lg px-5">
                        <i class="fas fa-save me-2" aria-hidden="true"></i>Salvar acesso
                    </button>
                </div>
            ''')
        )

    @staticmethod
    def _rotulo_usuario(u):
        nome = u.get_full_name()
        rotulo = f'{u.username} ({nome})' if nome else u.username
        if not u.has_usable_password():
            rotulo += ' — convite pendente'
        return rotulo

    def clean(self):
        cleaned = super().clean()
        # RN-2 (defesa em profundidade): mesmo com a UI limitada, revalida o
        # escopo no servidor — não confia no que veio no POST. Um id fora do
        # escopo já falha na escolha do campo (queryset limitado); aqui ele é
        # identificado, vira erro explícito e fica registrado em log.
        self.fora_do_escopo = []
        if self._conts is not None:
            for nome, qs in (('contabilidade', self._conts), ('imobiliaria', self._imobs)):
                bruto = str(self.data.get(self.add_prefix(nome)) or '').strip()
                if bruto.isdigit() and not qs.filter(pk=int(bruto)).exists():
                    self.fora_do_escopo.append(f'{nome}={bruto}')
                    if 'Fora do seu escopo de acesso.' not in self.errors.get(nome, []):
                        self.add_error(nome, 'Fora do seu escopo de acesso.')
            if self.fora_do_escopo:
                logger.warning('Concessão de acesso fora do escopo recusada: cadastrador=%s %s',
                               getattr(self.cadastrador, 'pk', None),
                               ' '.join(self.fora_do_escopo))
        return cleaned


# =============================================================================
# HU-28 — Cadastro de Usuário do Sistema (com acessos, no escopo do gestor)
# =============================================================================

class NovoUsuarioForm(forms.Form):
    """
    Cria um usuário interno + seus acessos em um único formulário.

    O escopo (contabilidades/imobiliárias disponíveis) e a validação de
    concessão são limitados ao `cadastrador` (RN-2). Credencial: por padrão a
    senha é definida aqui (troca obrigatória no 1º login); com `enviar_convite`
    o usuário define a própria senha por link de e-mail.
    """
    first_name = forms.CharField(label='Nome', max_length=30, widget=forms.TextInput(
        attrs={'placeholder': 'Ex.: Maria', 'autocomplete': 'off'}))
    last_name = forms.CharField(label='Sobrenome', max_length=30, widget=forms.TextInput(
        attrs={'placeholder': 'Ex.: Souza', 'autocomplete': 'off'}))
    email = forms.EmailField(label='E-mail de acesso', widget=forms.EmailInput(
        attrs={'placeholder': 'Ex.: maria@imobiliaria.com.br', 'autocomplete': 'off'}))
    is_admin = forms.BooleanField(label='Administrador', required=False)
    enviar_convite = forms.BooleanField(label='Enviar convite por e-mail', required=False)
    senha1 = forms.CharField(label='Senha inicial', required=False,
                             widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
                             strip=False)
    senha2 = forms.CharField(label='Confirmar senha', required=False,
                             widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
                             strip=False)

    def __init__(self, *args, cadastrador=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.cadastrador = cadastrador
        # Escopo do cadastrador: (contabilidade, [imobiliárias]) — RN-2.
        from .models import get_contabilidades_usuario, get_imobiliarias_usuario
        self.escopo = []
        self._imob_ids = set()
        if cadastrador is not None:
            for cont in get_contabilidades_usuario(cadastrador).order_by('nome'):
                imobs = list(get_imobiliarias_usuario(cadastrador, cont).order_by('nome'))
                if imobs:
                    self.escopo.append((cont, imobs))
                for im in imobs:
                    # UX33: ao voltar com erro, mantém o que foi marcado
                    # (sem envio, Editar já vem marcado)
                    im.marcada = bool(self.data.get(f'imob_{im.id}'))
                    im.pode_editar_marcado = (bool(self.data.get(f'edit_{im.id}'))
                                              if self.is_bound else True)
                    im.pode_excluir_marcado = bool(self.data.get(f'excl_{im.id}'))
                    self._imob_ids.add(im.id)
                    self.fields[f'imob_{im.id}'] = forms.BooleanField(required=False)
                    self.fields[f'edit_{im.id}'] = forms.BooleanField(required=False, initial=True)
                    self.fields[f'excl_{im.id}'] = forms.BooleanField(required=False)
        for name, field in self.fields.items():
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs.setdefault('class', 'form-check-input')
            else:
                w.attrs.setdefault('class', 'form-control')

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if get_user_model().objects.filter(email__iexact=email).exists() or \
           get_user_model().objects.filter(username__iexact=email).exists():
            raise ValidationError('Já existe um usuário com este e-mail.')
        return email

    def clean(self):
        cleaned = super().clean()
        convite = cleaned.get('enviar_convite')

        # Credencial: senha obrigatória e válida quando NÃO é convite.
        if not convite:
            s1, s2 = cleaned.get('senha1'), cleaned.get('senha2')
            if not s1:
                self.add_error('senha1', 'Defina a senha inicial ou marque "Enviar convite por e-mail".')
            elif s1 != s2:
                self.add_error('senha2', 'As senhas não conferem.')
            else:
                from django.contrib.auth.password_validation import validate_password
                try:
                    validate_password(s1)
                except ValidationError as e:
                    self.add_error('senha1', e)

        # RN-2: imobiliária fora do escopo enviada no POST → recusa o
        # formulário inteiro (nada é gravado) e registra em log.
        self.fora_do_escopo = sorted(
            int(m.group(1)) for k in self.data.keys()
            if (m := re.fullmatch(r'imob_(\d+)', k)) and int(m.group(1)) not in self._imob_ids)
        if self.fora_do_escopo:
            logger.warning('Cadastro de usuário com imobiliária fora do escopo recusado: '
                           'cadastrador=%s imobiliarias=%s',
                           getattr(self.cadastrador, 'pk', None), self.fora_do_escopo)
            raise ValidationError('Há imobiliária fora do seu escopo de acesso. '
                                  'Nenhum dado foi gravado.')

        # Acessos selecionados — dentro do escopo (RN-2), ao menos 1 (RN-3).
        self.acessos = []
        for im_id in self._imob_ids:
            if cleaned.get(f'imob_{im_id}'):
                self.acessos.append({
                    'imobiliaria_id': im_id,
                    'pode_editar': bool(cleaned.get(f'edit_{im_id}')),
                    'pode_excluir': bool(cleaned.get(f'excl_{im_id}')),
                })
        if not self.acessos:
            raise ValidationError('Selecione pelo menos uma imobiliária de acesso.')
        return cleaned

    def save(self):
        """Cria usuário + perfil + acessos atomicamente. Retorna o User."""
        from django.db import transaction
        from .models import (PerfilUsuario, AcessoUsuario, Imobiliaria)
        User = get_user_model()
        cd = self.cleaned_data
        email = cd['email']

        with transaction.atomic():
            user = User(username=email, email=email,
                        first_name=cd['first_name'], last_name=cd['last_name'])
            if cd.get('enviar_convite'):
                user.set_unusable_password()
            else:
                user.set_password(cd['senha1'])
            user.save()  # signal cria o PerfilUsuario

            perfil = user.perfil
            perfil.papel = PerfilUsuario.PAPEL_ADMIN if cd.get('is_admin') else PerfilUsuario.PAPEL_COMUM
            # Senha inicial definida pelo gestor ⇒ troca obrigatória no 1º acesso.
            perfil.deve_trocar_senha = not cd.get('enviar_convite')
            perfil.save(update_fields=['papel', 'deve_trocar_senha'])

            self.acessos_criados = []
            for ac in self.acessos:
                # Defesa em profundidade (RN-2): revalida escopo no servidor.
                if ac['imobiliaria_id'] not in self._imob_ids:
                    continue
                imob = Imobiliaria.objects.get(pk=ac['imobiliaria_id'])
                self.acessos_criados.append(AcessoUsuario.objects.create(
                    usuario=user, contabilidade=imob.contabilidade, imobiliaria=imob,
                    pode_editar=ac['pode_editar'], pode_excluir=ac['pode_excluir']))
        return user
