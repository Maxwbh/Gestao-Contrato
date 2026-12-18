"""
Views de autenticação e registro de usuários

Desenvolvedor: Maxwell da Silva Oliveira
"""
from django.shortcuts import render, redirect
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import LoginForm, RegistroUsuarioForm, AlterarSenhaForm, PerfilUsuarioForm


def login_view(request):
    """View de login"""
    if request.user.is_authenticated:
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f'Bem-vindo, {user.first_name or user.username}!')

            # Redirecionar para next só se for deste site (evita redirecionamento aberto)
            next_url = request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect('core:dashboard')
        else:
            messages.error(request, 'Usuário ou senha inválidos.')
    else:
        form = LoginForm()

    return render(request, 'accounts/login.html', {'form': form})


# D31: marcador (sem dado pessoal) para a página seguinte limpar favoritos e
# recentes do navegador — ver static/js/sair-limpa-navegacao.js.
MARCADOR_SAIDA = 'gc_saiu'


def logout_view(request):
    """View de logout (aceita link GET ou formulário POST)."""
    logout(request)
    messages.info(request, 'Você saiu do sistema.')
    response = redirect('accounts:login')
    response.set_cookie(MARCADOR_SAIDA, '1', max_age=300, samesite='Lax', httponly=False,
                        secure=request.is_secure())
    return response


def registro_view(request):
    """View de registro de novo usuário.

    HU-28.4: auto-registro aberto é desativado por padrão — só administradores
    cadastram usuários internos (Cadastros → Usuários). O portal do comprador
    tem fluxo próprio de auto-cadastro.
    """
    from django.conf import settings as _s
    if not getattr(_s, 'PERMITIR_AUTO_REGISTRO', False):
        messages.info(request, 'O cadastro é feito por um administrador. '
                               'Procure o responsável pela sua conta.')
        return redirect('accounts:login')

    if request.user.is_authenticated:
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = RegistroUsuarioForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f'Conta criada com sucesso! Bem-vindo, {user.first_name}!')
            return redirect('core:dashboard')
        else:
            messages.error(request, 'Corrija os erros abaixo.')
    else:
        form = RegistroUsuarioForm()

    return render(request, 'accounts/registro.html', {'form': form})


@login_required
def perfil_view(request):
    """View para ver e editar perfil"""
    if request.method == 'POST':
        form = PerfilUsuarioForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Perfil atualizado com sucesso!')
            return redirect('accounts:perfil')
    else:
        form = PerfilUsuarioForm(instance=request.user)

    return render(request, 'accounts/perfil.html', {'form': form})


@login_required
def alterar_senha_view(request):
    """View para alterar senha"""
    if request.method == 'POST':
        form = AlterarSenhaForm(request.POST)
        if form.is_valid():
            user = request.user
            if user.check_password(form.cleaned_data['senha_atual']):
                user.set_password(form.cleaned_data['nova_senha'])
                user.save()
                # HU-28: limpa a obrigatoriedade de troca no 1º acesso.
                perfil = getattr(user, 'perfil', None)
                if perfil is not None and perfil.deve_trocar_senha:
                    perfil.deve_trocar_senha = False
                    perfil.save(update_fields=['deve_trocar_senha'])
                update_session_auth_hash(request, user)  # Mantém logado
                messages.success(request, 'Senha alterada com sucesso!')
                return redirect('accounts:perfil')
            else:
                messages.error(request, 'Senha atual incorreta.')
    else:
        form = AlterarSenhaForm()

    return render(request, 'accounts/alterar_senha.html', {'form': form})
