"""
Middleware do Portal do Comprador.

``InatividadeCompradorMiddleware``: encerra a sessão aberta pelo portal depois
de ``PORTAL_SESSAO_INATIVIDADE_MIN`` minutos sem uso (ver ``sessao.py``).
A sessão da equipe não é tocada.

Depois de encerrar, o pedido segue normalmente já sem usuário: as telas com
``login_required`` mandam para a entrada do portal com ``?next=`` e a
mensagem de sessão expirada aparece lá.
"""
from django.contrib import messages
from django.contrib.auth import logout

from . import sessao


class InatividadeCompradorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if (user is not None and user.is_authenticated
                and hasattr(request, 'session') and sessao.sessao_expirada(request)):
            logout(request)
            messages.info(request, sessao.MENSAGEM_SESSAO_EXPIRADA)
        return self.get_response(request)
