"""
Sessão do Portal do Comprador: destino depois do login (``?next=``),
expiração por inatividade e limpeza de dados do navegador na saída.

Expiração por inatividade (revisão do portal, P2 "Conta e sessão")
--------------------------------------------------------------------
A sessão do comprador expira depois de ``PORTAL_SESSAO_INATIVIDADE_MIN``
minutos sem uso (padrão 30), com janela deslizante. Só vale para a sessão
aberta pelo portal: o login do comprador marca a sessão (``MARCA_SESSAO``) e
fixa a validade dela em ``set_expiry``. A sessão da equipe não tem a marca e
segue as regras globais (``SESSION_COOKIE_AGE``) — nada muda para ela.

Duas camadas:
1. ``set_expiry`` faz o cookie e o registro da sessão vencerem sozinhos se o
   navegador sumir;
2. ``InatividadeCompradorMiddleware`` registra o último uso e, passado o
   limite, encerra a sessão. Para não gravar a sessão em todo pedido, o último
   uso só é atualizado depois de ``INTERVALO_ATUALIZACAO`` segundos (a janela
   real fica entre limite − 60 s e o limite).
"""
import time
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

MARCA_SESSAO = 'portal_comprador'
CHAVE_ULTIMO_USO = 'portal_ultimo_uso'
INTERVALO_ATUALIZACAO = 60  # segundos

MENSAGEM_SESSAO_EXPIRADA = 'Sua sessão expirou por inatividade. Entre novamente.'

# Caminhos do portal que não são destino de volta depois do login: telas de
# entrada/conta e endereços que não são páginas (API, PWA).
_PREFIXO_PORTAL = '/portal/'
_FORA_DO_NEXT = (
    '/portal/login/', '/portal/logout/', '/portal/cadastro/', '/portal/esqueci-senha/',
    '/portal/redefinir-senha/', '/portal/verificar-email/', '/portal/reenviar-verificacao/',
    '/portal/confirmar-email/', '/portal/api/', '/portal/sw.js', '/portal/manifest.json',
)


def inatividade_segundos():
    """Tempo máximo sem uso da sessão do comprador, em segundos."""
    minutos = int(getattr(settings, 'PORTAL_SESSAO_INATIVIDADE_MIN', 30) or 30)
    return max(minutos, 1) * 60


def destino_pos_login(request):
    """
    Para onde ir depois do login: o ``next`` (POST ou GET) quando é um endereço
    deste site, dentro do portal e numa página de verdade; senão o painel.
    """
    padrao = reverse('portal_comprador:dashboard')
    proximo = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if not proximo:
        return padrao
    if not url_has_allowed_host_and_scheme(
            proximo, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return padrao
    partes = urlsplit(proximo)
    # Só caminho relativo ao site (sem esquema/host): evita "https://este-site/..."
    # com host trocado por cabeçalho e mantém o destino dentro do portal.
    if partes.scheme or partes.netloc:
        return padrao
    caminho = partes.path or ''
    if not caminho.startswith(_PREFIXO_PORTAL) or caminho.startswith(_FORA_DO_NEXT):
        return padrao
    if '\\' in proximo or '//' in caminho:
        return padrao
    # "/portal/../admin/" e "/portal/%2e%2e/..." saem do portal depois que o
    # navegador normaliza o caminho: segmentos "." e ".." não são aceitos.
    segmentos = unquote(caminho).split('/')
    if '.' in segmentos or '..' in segmentos or '\\' in unquote(caminho):
        return padrao
    return proximo


def iniciar_sessao_portal(request):
    """Marca a sessão recém-aberta como do portal e aplica a validade por inatividade."""
    request.session[MARCA_SESSAO] = True
    request.session[CHAVE_ULTIMO_USO] = int(time.time())
    request.session.set_expiry(inatividade_segundos())


def sessao_expirada(request, agora=None):
    """
    True quando a sessão do portal passou do limite sem uso. Se ainda vale,
    renova o último uso (no máximo a cada ``INTERVALO_ATUALIZACAO`` s).
    """
    sessao = request.session
    if not sessao.get(MARCA_SESSAO):
        return False
    agora = int(agora if agora is not None else time.time())
    ultimo = sessao.get(CHAVE_ULTIMO_USO)
    limite = inatividade_segundos()
    if ultimo is not None and agora - int(ultimo) > limite:
        return True
    if ultimo is None or agora - int(ultimo) >= INTERVALO_ATUALIZACAO:
        sessao[CHAVE_ULTIMO_USO] = agora
        sessao.set_expiry(limite)  # grava a sessão: o cookie e o registro deslizam
    return False


# Cabeçalho da resposta de saída: o navegador apaga o cache HTTP e o
# armazenamento do site (Cache Storage do service worker, localStorage,
# IndexedDB e o próprio service worker). Cookies não entram — a sessão já foi
# encerrada pelo logout e as mensagens seguem para a tela de entrada.
CLEAR_SITE_DATA = '"cache", "storage"'
