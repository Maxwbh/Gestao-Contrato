"""
Forms de autenticação e registro de usuários

Desenvolvedor: Maxwell da Silva Oliveira
"""
from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, PasswordResetForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password


class PasswordResetEquipeForm(PasswordResetForm):
    """
    "Esqueci a senha" da equipe (/accounts/password_reset/).

    Contas do Portal do Comprador ficam de fora: elas recuperam a senha só pelo
    portal, que envia o link ao e-mail do cadastro da imobiliária. Por aqui um
    e-mail antigo de ``User.email`` serviria de porta dos fundos para a conta.
    """

    def get_users(self, email):
        for user in super().get_users(email):
            if not User.objects.filter(pk=user.pk, acesso_comprador__isnull=False).exists():
                yield user


class LoginForm(AuthenticationForm):
    """Formulário de login customizado"""
    username = forms.CharField(
        label='Usuário',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite seu usuário',
            'autofocus': True
        })
    )
    password = forms.CharField(
        label='Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite sua senha'
        })
    )

    error_messages = {
        **AuthenticationForm.error_messages,
        'conta_do_portal': (
            'Esta é uma conta do Portal do Comprador. Entre pelo portal, '
            'com o CPF ou CNPJ e a senha.'
        ),
    }

    def confirm_login_allowed(self, user):
        """
        A conta só do Portal do Comprador não entra por aqui: o login do
        portal confere a confirmação do e-mail, o bloqueio por documento e a
        expiração por inatividade, que esta tela não aplica.
        """
        super().confirm_login_allowed(user)
        from core.middleware import IsolamentoAcessoMiddleware
        if IsolamentoAcessoMiddleware._e_somente_comprador(user):
            raise forms.ValidationError(
                self.error_messages['conta_do_portal'], code='conta_do_portal')


class RegistroUsuarioForm(UserCreationForm):
    """Formulário de registro de novo usuário"""
    first_name = forms.CharField(
        label='Nome',
        max_length=30,
        required=True,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Seu nome'
        })
    )
    last_name = forms.CharField(
        label='Sobrenome',
        max_length=30,
        required=True,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Seu sobrenome'
        })
    )
    email = forms.EmailField(
        label='E-mail',
        required=True,
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'seu@email.com'
        })
    )
    username = forms.CharField(
        label='Nome de Usuário',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Escolha um nome de usuário'
        })
    )
    password1 = forms.CharField(
        label='Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Crie uma senha'
        })
    )
    password2 = forms.CharField(
        label='Confirmar Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Repita a senha'
        })
    )

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'username', 'password1', 'password2']

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError('Este e-mail já está em uso.')
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.first_name = self.cleaned_data['first_name']
        user.last_name = self.cleaned_data['last_name']
        if commit:
            user.save()
        return user


class AlterarSenhaForm(forms.Form):
    """Formulário para alterar senha"""

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    senha_atual = forms.CharField(
        label='Senha Atual',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite sua senha atual'
        })
    )
    nova_senha = forms.CharField(
        label='Nova Senha',
        min_length=8,
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Digite a nova senha'
        })
    )
    confirmar_senha = forms.CharField(
        label='Confirmar Nova Senha',
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Confirme a nova senha'
        })
    )

    def clean(self):
        cleaned_data = super().clean()
        nova_senha = cleaned_data.get('nova_senha')
        confirmar_senha = cleaned_data.get('confirmar_senha')

        if nova_senha and confirmar_senha and nova_senha != confirmar_senha:
            raise forms.ValidationError('As senhas não conferem.')

        # Mesma regra de senha do projeto (AUTH_PASSWORD_VALIDATORS).
        if nova_senha and 'nova_senha' not in self.errors:
            try:
                validate_password(nova_senha, self.usuario)
            except forms.ValidationError as e:
                self.add_error('nova_senha', e)

        return cleaned_data


class PerfilUsuarioForm(forms.ModelForm):
    """Formulário para editar perfil do usuário"""
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email']
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }
        labels = {
            'first_name': 'Nome',
            'last_name': 'Sobrenome',
            'email': 'E-mail',
        }
