"""
Navegação por usuário (4ª revisão de UX dos menus, P2).

- UX23: preferência do menu lateral (ligado/recolhido) guardada no perfil do
  usuário, e não mais no navegador (que valia para todos no mesmo computador);
- favoritos guardados por usuário no servidor; continuam ao sair do sistema
  (os recentes, não: seguem apagados ao sair — D31).

Só aceita endereços internos (caminho começando com "/"); o favorito é só um
atalho: a tela de destino continua verificando o acesso.
"""
import json
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from core.models import FavoritoNavegacao, PerfilUsuario

TIPOS_VALIDOS = {t for t, _ in FavoritoNavegacao.TIPO_CHOICES}


def _sim(valor) -> bool:
    return str(valor).strip().lower() in ('1', 'true', 'sim', 'on')


def endereco_interno(url) -> str | None:
    """Devolve o endereço se for um caminho interno do sistema; senão, None."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > 500 or not url.startswith('/') or url.startswith('//'):
        return None
    if '\\' in url or any(ord(c) < 32 for c in url):
        return None
    partes = urlsplit(url)
    if partes.scheme or partes.netloc:
        return None
    return url


def _titulo(valor) -> str:
    titulo = ' '.join(str(valor or '').split())
    return titulo[:150]


def favoritos_do_usuario(user) -> list[dict]:
    if not getattr(user, 'is_authenticated', False):
        return []
    return [f.como_dict() for f in FavoritoNavegacao.objects.filter(usuario=user)[:FavoritoNavegacao.LIMITE]]


def _adicionar(user, url, titulo, tipo) -> bool:
    """Adiciona no topo da lista; respeita o limite (o mais antigo sai)."""
    if FavoritoNavegacao.objects.filter(usuario=user, url=url).exists():
        return False
    FavoritoNavegacao.objects.filter(usuario=user).update(ordem=F('ordem') + 1)
    FavoritoNavegacao.objects.create(usuario=user, url=url, titulo=titulo, tipo=tipo, ordem=0)
    excedentes = list(FavoritoNavegacao.objects.filter(usuario=user)
                      .values_list('pk', flat=True)[FavoritoNavegacao.LIMITE:])
    if excedentes:
        FavoritoNavegacao.objects.filter(pk__in=excedentes).delete()
    return True


@login_required
@require_POST
def api_preferencias_menu(request):
    perfil, _ = PerfilUsuario.objects.get_or_create(usuario=request.user)
    campos = []
    if 'menu_lateral' in request.POST:
        perfil.menu_lateral = _sim(request.POST['menu_lateral'])
        campos.append('menu_lateral')
    if 'menu_lateral_recolhido' in request.POST:
        perfil.menu_lateral_recolhido = _sim(request.POST['menu_lateral_recolhido'])
        campos.append('menu_lateral_recolhido')
    if campos:
        perfil.save(update_fields=campos + ['atualizado_em'])
    return JsonResponse({'menu_lateral': perfil.menu_lateral,
                         'menu_lateral_recolhido': perfil.menu_lateral_recolhido})


@login_required
@require_GET
def api_favoritos(request):
    return JsonResponse({'favoritos': favoritos_do_usuario(request.user)})


@login_required
@require_POST
def api_favoritos_alternar(request):
    url = endereco_interno(request.POST.get('url'))
    titulo = _titulo(request.POST.get('titulo'))
    tipo = request.POST.get('tipo') or FavoritoNavegacao.TIPO_TELA
    if not url or not titulo or tipo not in TIPOS_VALIDOS:
        return JsonResponse({'erro': 'Favorito inválido.'}, status=400)
    with transaction.atomic():
        apagados, _ = FavoritoNavegacao.objects.filter(usuario=request.user, url=url).delete()
        favorito = False
        if not apagados:
            favorito = _adicionar(request.user, url, titulo, tipo)
    return JsonResponse({'favorito': favorito, 'favoritos': favoritos_do_usuario(request.user)})


@login_required
@require_POST
def api_favoritos_importar(request):
    """Leva para o servidor os favoritos que estavam só no navegador (uma vez)."""
    try:
        itens = json.loads(request.POST.get('itens') or '[]')
    except (TypeError, ValueError):
        itens = []
    if not isinstance(itens, list):
        itens = []
    importados = 0
    with transaction.atomic():
        # do último para o primeiro, para manter a ordem que o usuário via
        for item in reversed(itens[:FavoritoNavegacao.LIMITE]):
            if not isinstance(item, dict):
                continue
            url = endereco_interno(item.get('url'))
            titulo = _titulo(item.get('titulo'))
            tipo = item.get('tipo') or FavoritoNavegacao.TIPO_TELA
            if url and titulo and tipo in TIPOS_VALIDOS and _adicionar(request.user, url, titulo, tipo):
                importados += 1
    return JsonResponse({'importados': importados, 'favoritos': favoritos_do_usuario(request.user)})
