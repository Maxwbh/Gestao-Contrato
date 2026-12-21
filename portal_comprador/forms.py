"""
Formulários do Portal do Comprador

Inclui:
- Formulário de auto-cadastro por CPF/CNPJ
- Formulário de login
- Formulário de atualização de dados pessoais
- Formulário de alteração de senha
"""
from django import forms
from django.db import models
from django.contrib.auth.password_validation import (
    MinimumLengthValidator, get_default_password_validators, validate_password,
)
from django.core.exceptions import ValidationError
import re

from core.models import Comprador
from core.validators import validar_cnpj, validar_cpf

from . import seguranca


def tamanho_minimo_senha():
    """
    Tamanho mínimo da senha, lido dos validadores do projeto
    (``AUTH_PASSWORD_VALIDATORS``) — a ajuda da tela não diverge da regra.
    """
    minimos = [v.min_length for v in get_default_password_validators()
               if isinstance(v, MinimumLengthValidator)]
    return max(minimos) if minimos else 1


def ajuda_senha():
    return (f'Mínimo de {tamanho_minimo_senha()} caracteres. Evite senhas comuns, '
            'só com números ou parecidas com seus dados.')


class SenhaComRegraDoProjetoMixin:
    """
    Ajuda e dica de tamanho dos campos de senha nova a partir dos validadores do
    projeto. A regra em si continua em ``validate_password`` (todas as falhas
    aparecem, uma por linha).
    """
    campos_senha_nova = ()

    def _aplicar_regra_senha(self):
        minimo = tamanho_minimo_senha()
        for i, nome in enumerate(self.campos_senha_nova):
            campo = self.fields[nome]
            campo.widget.attrs['minlength'] = minimo
            campo.widget.attrs.setdefault('autocomplete', 'new-password')
            if i == 0:
                campo.help_text = ajuda_senha()


def cadastros_do_documento(documento):
    """Cadastros de comprador com o CPF/CNPJ (só dígitos), com ou sem máscara."""
    if len(documento) == 11:
        fmt = f'{documento[:3]}.{documento[3:6]}.{documento[6:9]}-{documento[9:]}'
        return Comprador.objects.filter(models.Q(cpf=documento) | models.Q(cpf=fmt))
    fmt = f'{documento[:2]}.{documento[2:5]}.{documento[5:8]}/{documento[8:12]}-{documento[12:]}'
    return Comprador.objects.filter(models.Q(cnpj=documento) | models.Q(cnpj=fmt))


class AutoCadastroForm(SenhaComRegraDoProjetoMixin, forms.Form):
    """
    Formulário para auto-cadastro do comprador.

    O comprador informa CPF ou CNPJ e cria uma senha para acessar o portal.
    O sistema verifica se existe um comprador com esse documento.
    """
    documento = forms.CharField(
        max_length=18,
        label='CPF ou CNPJ',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite seu CPF ou CNPJ',
            'autocomplete': 'off'
        }),
        help_text='Digite apenas números ou com pontuação'
    )
    email = forms.EmailField(
        label='E-mail',
        widget=forms.EmailInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite seu e-mail'
        }),
        help_text='Informe o mesmo e-mail cadastrado no contrato'
    )
    # Tamanho mínimo e ajuda vêm de AUTH_PASSWORD_VALIDATORS (ver __init__).
    senha = forms.CharField(
        label='Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Crie uma senha'
        }),
    )
    confirmar_senha = forms.CharField(
        label='Confirmar Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Confirme sua senha'
        })
    )
    campos_senha_nova = ('senha', 'confirmar_senha')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_regra_senha()

    def clean_documento(self):
        """Limpa e valida o documento (CPF ou CNPJ, com dígitos verificadores)."""
        documento = self.cleaned_data['documento']
        # Remove caracteres não numéricos
        documento_limpo = re.sub(r'\D', '', documento)

        if len(documento_limpo) == 11:
            validar_cpf(documento_limpo)
            return documento_limpo
        elif len(documento_limpo) == 14:
            validar_cnpj(documento_limpo)
            return documento_limpo
        else:
            raise ValidationError('CPF deve ter 11 dígitos ou CNPJ deve ter 14 dígitos')

    def clean_senha(self):
        senha = self.cleaned_data.get('senha')
        if senha:
            try:
                validate_password(senha)
            except ValidationError as e:
                raise ValidationError(list(e.messages))
        return senha

    def clean(self):
        """
        Erros de formato (documento, senha fraca, senhas diferentes) ficam no
        campo. O resto NÃO vira erro: sem contrato, cadastro sem e-mail, e-mail
        que não confere e conta já existente recebem a mesma resposta neutra
        na view (não revela quem é cliente — LGPD). Aqui só se apura:

        - ``comprador``: cadastro cujo e-mail confere e pode abrir a conta
          (None quando não há);
        - ``acesso_existente``: a conta que já existe para o documento.
        """
        cleaned_data = super().clean()
        senha = cleaned_data.get('senha')
        confirmar_senha = cleaned_data.get('confirmar_senha')

        if senha and confirmar_senha and senha != confirmar_senha:
            self.add_error('confirmar_senha', 'As senhas não coincidem')

        documento = cleaned_data.get('documento')
        email = cleaned_data.get('email')
        cleaned_data['comprador'] = None
        cleaned_data['acesso_existente'] = None

        if documento and not self.errors:
            # D34 (bug 35): o mesmo CPF/CNPJ pode ter um cadastro em cada
            # imobiliária. A conta (uma por documento) é criada com o cadastro
            # cujo e-mail confere; os demais só entram depois de verificados.
            cadastros = list(cadastros_do_documento(documento).order_by('pk'))

            # A conta é uma por documento
            cleaned_data['acesso_existente'] = next(
                (c.acesso_portal for c in cadastros if hasattr(c, 'acesso_portal')), None)

            # HU-21 RN-02: sem e-mail no cadastro não há como provar a identidade.
            informado = (email or '').strip().lower()
            cleaned_data['comprador'] = next(
                (c for c in cadastros
                 if informado and (c.email or '').strip().lower() == informado),
                None,
            )

        return cleaned_data


class LoginCompradorForm(forms.Form):
    """
    Formulário de login do comprador.

    O comprador pode fazer login usando CPF/CNPJ e senha.
    """
    documento = forms.CharField(
        max_length=18,
        label='CPF ou CNPJ',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite seu CPF ou CNPJ',
            'autocomplete': 'off'
        })
    )
    senha = forms.CharField(
        label='Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite sua senha'
        })
    )

    def clean_documento(self):
        """Limpa o documento (CPF ou CNPJ)"""
        documento = self.cleaned_data['documento']
        # Remove caracteres não numéricos
        return re.sub(r'\D', '', documento)


class DadosPessoaisForm(forms.ModelForm):
    """
    Formulário para atualização de dados pessoais pelo comprador.

    O comprador só pode alterar:
    - Nome
    - Endereço de correspondência (CEP, logradouro, número, complemento, bairro, cidade, estado)
    - E-mail
    - Telefone/Celular
    """
    class Meta:
        model = Comprador
        fields = [
            'nome',
            'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
            'email', 'telefone', 'celular',
            'notificar_email', 'notificar_sms', 'notificar_whatsapp',
        ]
        widgets = {
            'nome': forms.TextInput(attrs={
                'class': 'form-control',
                'readonly': 'readonly'  # Nome só pode ser visualizado
            }),
            'cep': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '00000-000',
                'data-viacep': 'true'
            }),
            'logradouro': forms.TextInput(attrs={'class': 'form-control'}),
            'numero': forms.TextInput(attrs={'class': 'form-control'}),
            'complemento': forms.TextInput(attrs={'class': 'form-control'}),
            'bairro': forms.TextInput(attrs={'class': 'form-control'}),
            'cidade': forms.TextInput(attrs={'class': 'form-control'}),
            'estado': forms.Select(attrs={'class': 'form-select'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'telefone': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '(00) 0000-0000'
            }),
            'celular': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '(00) 00000-0000'
            }),
            'notificar_email': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'notificar_sms': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'notificar_whatsapp': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    # Troca de e-mail: exige a senha atual e só vale depois da confirmação
    # pelo link enviado ao NOVO endereço (a view envia). Até lá o e-mail
    # gravado não muda.
    senha_atual = forms.CharField(
        required=False,
        label='Senha atual (obrigatória para trocar o e-mail)',
        strip=False,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'autocomplete': 'current-password',
            'placeholder': 'Só para trocar o e-mail',
        }),
    )

    field_order = [
        'nome', 'cep', 'logradouro', 'numero', 'complemento', 'bairro', 'cidade', 'estado',
        'email', 'senha_atual', 'telefone', 'celular',
        'notificar_email', 'notificar_sms', 'notificar_whatsapp',
    ]

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.email_original = self.instance.email or ''
        self.novo_email = None
        # Marcar campos que o comprador NÃO pode alterar como readonly
        self.fields['nome'].widget.attrs['readonly'] = True

    def clean(self):
        cleaned_data = super().clean()
        if 'email' not in cleaned_data:
            return cleaned_data
        novo = (cleaned_data.get('email') or '').strip()
        if novo.lower() == self.email_original.strip().lower():
            return cleaned_data
        if not novo:
            self.add_error('email', 'Para remover o e-mail, fale com a imobiliária.')
            return cleaned_data
        senha = cleaned_data.get('senha_atual') or ''
        if not senha:
            self.add_error('senha_atual', 'Informe a senha atual para trocar o e-mail.')
        elif self.usuario is None:
            self.add_error('senha_atual', 'Senha atual incorreta.')
        elif seguranca.senha_atual_bloqueada(self.usuario):
            self.add_error('senha_atual', seguranca.MENSAGEM_SENHA_ATUAL_BLOQUEADA)
        elif not seguranca.conferir_senha_atual(self.usuario, senha):
            self.add_error('senha_atual', 'Senha atual incorreta.')
        else:
            self.novo_email = novo
        return cleaned_data

    def _post_clean(self):
        super()._post_clean()
        # O e-mail novo fica pendente: o cadastro mantém o atual até a confirmação.
        self.instance.email = self.email_original


class AlterarSenhaCompradorForm(SenhaComRegraDoProjetoMixin, forms.Form):
    """
    Formulário para alteração de senha do comprador.
    """
    senha_atual = forms.CharField(
        label='Senha Atual',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite sua senha atual'
        })
    )
    # Tamanho mínimo e ajuda vêm de AUTH_PASSWORD_VALIDATORS (ver __init__).
    nova_senha = forms.CharField(
        label='Nova Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite a nova senha'
        }),
    )
    confirmar_senha = forms.CharField(
        label='Confirmar Nova Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Confirme a nova senha'
        })
    )
    campos_senha_nova = ('nova_senha', 'confirmar_senha')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['senha_atual'].widget.attrs.setdefault('autocomplete', 'current-password')
        self._aplicar_regra_senha()

    def clean_nova_senha(self):
        nova_senha = self.cleaned_data.get('nova_senha')
        if nova_senha:
            try:
                validate_password(nova_senha)
            except ValidationError as e:
                raise ValidationError(list(e.messages))
        return nova_senha

    def clean(self):
        cleaned_data = super().clean()
        nova_senha = cleaned_data.get('nova_senha')
        confirmar_senha = cleaned_data.get('confirmar_senha')

        if nova_senha and confirmar_senha and nova_senha != confirmar_senha:
            raise ValidationError('As senhas não coincidem')

        return cleaned_data


class EsqueciSenhaForm(forms.Form):
    """Solicita redefinição de senha por CPF/CNPJ."""
    documento = forms.CharField(
        max_length=18,
        label='CPF ou CNPJ',
        widget=forms.TextInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite seu CPF ou CNPJ',
            'autocomplete': 'off',
        }),
    )

    def clean_documento(self):
        doc = re.sub(r'\D', '', self.cleaned_data['documento'])
        if len(doc) not in (11, 14):
            raise ValidationError('CPF deve ter 11 dígitos ou CNPJ deve ter 14 dígitos')
        return doc

    def clean(self):
        cleaned_data = super().clean()
        doc = cleaned_data.get('documento')
        if not doc:
            return cleaned_data

        if len(doc) == 11:
            cpf_fmt = f'{doc[:3]}.{doc[3:6]}.{doc[6:9]}-{doc[9:]}'
            comprador = models.Q(cpf=doc) | models.Q(cpf=cpf_fmt)
        else:
            cnpj_fmt = f'{doc[:2]}.{doc[2:5]}.{doc[5:8]}/{doc[8:12]}-{doc[12:]}'
            comprador = models.Q(cnpj=doc) | models.Q(cnpj=cnpj_fmt)

        from core.models import Comprador as CompradorModel
        obj = (
            CompradorModel.objects.filter(comprador, acesso_portal__isnull=False)
            .exclude(email__isnull=True).exclude(email='')
            .select_related('acesso_portal').first()
        )

        # HU-21: não gera erro de formulário — a view responde sempre com a
        # mesma mensagem neutra e só envia o e-mail quando há conta com e-mail
        # (não revela se o documento tem conta no portal).
        cleaned_data['acesso'] = obj.acesso_portal if obj else None
        return cleaned_data


class RedefinirSenhaForm(SenhaComRegraDoProjetoMixin, forms.Form):
    """Nova senha via link de redefinição."""
    # Tamanho mínimo e ajuda vêm de AUTH_PASSWORD_VALIDATORS (ver __init__).
    nova_senha = forms.CharField(
        label='Nova Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Digite a nova senha',
        }),
    )
    confirmar_senha = forms.CharField(
        label='Confirmar Nova Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control form-control-lg',
            'placeholder': 'Confirme a nova senha',
        }),
    )
    campos_senha_nova = ('nova_senha', 'confirmar_senha')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._aplicar_regra_senha()

    def clean_nova_senha(self):
        senha = self.cleaned_data.get('nova_senha')
        if senha:
            try:
                validate_password(senha)
            except ValidationError as e:
                raise ValidationError(list(e.messages))
        return senha

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('nova_senha') != cleaned_data.get('confirmar_senha'):
            raise ValidationError('As senhas não coincidem')
        return cleaned_data


class ComprovanteUploadForm(forms.Form):
    """
    Roadmap 34.4: formulário para o comprador enviar comprovante de pagamento.
    """
    FORMA_CHOICES = [
        ('PIX', 'PIX'),
        ('TED', 'Transferência (TED/DOC)'),
        ('DINHEIRO', 'Dinheiro'),
        ('BOLETO', 'Boleto Bancário'),
        ('OUTRO', 'Outro'),
    ]

    valor_informado = forms.DecimalField(
        label='Valor pago (R$)',
        max_digits=12,
        decimal_places=2,
        min_value=0.01,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
    )
    data_pagamento_informada = forms.DateField(
        label='Data do pagamento',
        # O campo type=date do navegador só aceita AAAA-MM-DD; no formato local
        # (dd/mm/aaaa) o valor inicial chegava vazio e bloqueava o envio.
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}, format='%Y-%m-%d'),
        input_formats=['%Y-%m-%d', '%d/%m/%Y'],
    )
    forma_pagamento = forms.ChoiceField(
        label='Forma de pagamento',
        choices=FORMA_CHOICES,
        initial='PIX',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    comprovante = forms.FileField(
        label='Comprovante (PDF ou imagem)',
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'image/*,.pdf'}),
    )
    observacoes_comprador = forms.CharField(
        label='Observações',
        required=False,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
    )

    def clean_comprovante(self):
        arquivo = self.cleaned_data.get('comprovante')
        if not arquivo:
            return arquivo
        # Limite: 10 MB
        if arquivo.size > 10 * 1024 * 1024:
            raise ValidationError('Arquivo muito grande (máx 10 MB).')
        nome_lower = arquivo.name.lower()
        extensoes_validas = ('.pdf', '.jpg', '.jpeg', '.png', '.webp')
        if not nome_lower.endswith(extensoes_validas):
            raise ValidationError(
                'Formato não suportado. Envie PDF, JPG, PNG ou WebP.'
            )

        # Valida magic bytes (cabeçalho real do arquivo), não só a extensão.
        # Defesa contra upload de HTML/SVG renomeado para .pdf que poderia
        # causar XSS armazenado quando servido pelo MEDIA.
        cabecalho = arquivo.read(12)
        arquivo.seek(0)
        assinaturas = (
            b'%PDF-',                 # PDF
            b'\xff\xd8\xff',          # JPEG
            b'\x89PNG\r\n\x1a\n',     # PNG
            b'RIFF',                  # WEBP (RIFF....WEBP)
        )
        if not any(cabecalho.startswith(sig) for sig in assinaturas):
            raise ValidationError(
                'Conteúdo do arquivo não corresponde à extensão. '
                'Envie um PDF, JPG, PNG ou WebP válido.'
            )
        # WebP exige confirmação adicional do marker WEBP no byte 8
        if cabecalho.startswith(b'RIFF') and not cabecalho[8:12] == b'WEBP':
            raise ValidationError('Arquivo WebP inválido.')

        return arquivo
