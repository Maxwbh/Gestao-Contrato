"""
Middleware do Portal do Comprador.

``InatividadeCompradorMiddleware``:

- encerra a sessão aberta pelo portal depois de ``PORTAL_SESSAO_INATIVIDADE_MIN``
  minutos sem uso (ver ``sessao.py``);
- marca as respostas do portal a quem está logado como ``private, no-store``:
  o "voltar" do navegador não mostra dados pessoais depois de sair ou de a
  sessão expirar.

A sessão da equipe não é tocada.

Depois de encerrar, o pedido segue normalmente já sem usuário: as telas com
``login_required`` mandam para a entrada do portal com ``?next=`` e a
mensagem de sessão expirada aparece lá.
"""
from django.contrib import messages
from django.contrib.auth import logout
from django.utils.cache import patch_cache_control

from . import sessao


class InatividadeCompradorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        logado = user is not None and user.is_authenticated
        if logado and hasattr(request, 'session') and sessao.sessao_expirada(request):
            logout(request)
            messages.info(request, sessao.MENSAGEM_SESSAO_EXPIRADA)
        response = self.get_response(request)
        if logado and request.path.startswith('/portal/'):
            patch_cache_control(response, private=True, no_store=True)
        return response
