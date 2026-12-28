/*
 * Menus — 4ª revisão de UX, P2.
 *
 *  - gcPostNavegacao(url, dados): POST (form) com o token CSRF da página;
 *    usado pela preferência do menu (UX23) e pelos favoritos (no servidor).
 *  - gcRotuloDoLink(a): nome do item do menu sem os contadores (ex.: "Reajustes
 *    pendentes", e não "Reajustes pendentes2").
 *  - UX22: marca com aria-current="page" o item do submenu da página atual
 *    (computador, celular e menu lateral) — o CSS destaca esse item.
 *  - UX25: estrela para favoritar direto pelo submenu; grupo Favoritos do
 *    menu do celular/lateral atualizado na hora.
 */
(function (raiz) {
    'use strict';

    function tokenCsrf() {
        var el = document.querySelector('input[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }

    raiz.gcPostNavegacao = function (url, dados) {
        var corpo = new URLSearchParams();
        Object.keys(dados || {}).forEach(function (k) { corpo.append(k, dados[k]); });
        return fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {'X-CSRFToken': tokenCsrf(), 'X-Requested-With': 'XMLHttpRequest'},
            body: corpo
        }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
        });
    };

    raiz.gcRotuloDoLink = function (a) {
        var copia = a.cloneNode(true);
        copia.querySelectorAll('.badge-notify, .badge-atendimentos, .badge, .menu-fav').forEach(function (b) { b.remove(); });
        return copia.textContent.replace(/\s+/g, ' ').trim();
    };

    /* ── UX22: item da página atual ─────────────────────────────────────── */
    // Endereço igual (com filtros) vence; sem isso, vale o item sem filtros
    // da mesma tela (ex.: /financeiro/parcelas/?page=2 → "Todas as parcelas").
    function itemAtual(links, loc) {
        var completo = loc.pathname + loc.search;
        var exatos = links.filter(function (a) { return a.getAttribute('href') === completo; });
        if (exatos.length) return exatos;
        var filtrosDoMenu = ['status_boleto'];
        var temFiltroDoMenu = filtrosDoMenu.some(function (f) { return new URLSearchParams(loc.search).has(f); });
        if (temFiltroDoMenu) return [];
        return links.filter(function (a) { return a.getAttribute('href') === loc.pathname; });
    }
    raiz.gcNavItemAtual = itemAtual;

    function marcarAtual() {
        var links = Array.prototype.slice.call(document.querySelectorAll(
            '.app-dropdown li > a[href^="/"]:not([download]), #mobile-sidenav details li > a[href^="/"]:not([download])'));
        itemAtual(links, raiz.location).forEach(function (a) {
            a.setAttribute('aria-current', 'page');
            a.closest('li').classList.add('menu-item-atual');
        });
    }

    /* ── UX25: favoritar direto pelo submenu ─────────────────────────────── */
    function pintarEstrela(b, fav, titulo) {
        b.setAttribute('aria-pressed', fav ? 'true' : 'false');
        b.setAttribute('aria-label', (fav ? 'Remover dos favoritos: ' : 'Adicionar aos favoritos: ') + titulo);
        b.title = fav ? 'Remover dos favoritos' : 'Adicionar aos favoritos';
        b.innerHTML = '<i class="' + (fav ? 'fas' : 'far') + ' fa-star" aria-hidden="true"></i>';
        b.closest('li').classList.toggle('menu-item-favorito', !!fav);
    }

    function estrelas() {
        if (!raiz.gcNavAlternarFavorito) return;
        var links = document.querySelectorAll(
            '.app-dropdown li > a[href^="/"]:not([download]), #mobile-sidenav details:not(.menu-favoritos-det) li > a[href^="/"]:not([download])');
        links.forEach(function (a) {
            if (a.closest('.menu-favoritos')) return;
            var li = a.closest('li');
            if (!li || li.querySelector('.menu-fav')) return;
            var url = a.getAttribute('href'), titulo = raiz.gcRotuloDoLink(a);
            var b = document.createElement('button');
            b.type = 'button';
            b.className = 'menu-fav';
            b.setAttribute('data-url', url);
            li.classList.add('menu-item-com-fav');
            li.appendChild(b);
            pintarEstrela(b, raiz.gcNavEhFavorito(url), titulo);
            b._gcFav = {url: url, titulo: titulo};
        });
    }

    // O clique na estrela é tratado na captura da janela, antes do ouvinte
    // (também em captura) que fecha o submenu: favoritar não fecha o menu.
    raiz.addEventListener('click', function (e) {
        var b = e.target && e.target.closest && e.target.closest('.menu-fav');
        if (!b || !b._gcFav) return;
        e.preventDefault();
        e.stopPropagation();
        var f = b._gcFav;
        raiz.gcNavAlternarFavorito({url: f.url, titulo: f.titulo, tipo: 'tela'})
            .catch(function () { pintarEstrela(b, raiz.gcNavEhFavorito(f.url), f.titulo); });
    }, true);

    function escHtml(s) {
        return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    // Grupo Favoritos (celular/lateral) e estrelas acompanham qualquer mudança.
    document.addEventListener('gc:favoritos', function (e) {
        var lista = e.detail || [];
        var grupo = document.querySelector('#mobile-sidenav .menu-favoritos');
        if (grupo) {
            grupo.hidden = !lista.length;
            var ul = grupo.querySelector('.js-lista-favoritos');
            ul.innerHTML = lista.map(function (f) {
                return '<li><a href="' + escHtml(f.url) + '" data-fav-tipo="' + escHtml(f.tipo) + '">'
                    + '<i class="fas fa-star" aria-hidden="true"></i> ' + escHtml(f.titulo) + '</a></li>';
            }).join('');
        }
        document.querySelectorAll('.menu-fav').forEach(function (b) {
            var a = b.closest('li').querySelector('a');
            pintarEstrela(b, lista.some(function (f) { return f.url === b.getAttribute('data-url'); }),
                raiz.gcRotuloDoLink(a));
        });
    });

    /* ── Menu lateral: a rolagem continua a mesma ao trocar de página ───────
       Guarda a posição ao sair da página (só nesta aba) e a restaura; se o
       item da página atual ficar fora da área visível, ele é trazido à vista. */
    var CHAVE_ROLAGEM = 'gc_menu_lateral_rolagem';
    function menuLateralFixo() {
        return document.documentElement.classList.contains('menu-lateral')
            && raiz.matchMedia('(min-width: 993px)').matches;
    }
    function guardarRolagem() {
        var sn = document.getElementById('mobile-sidenav');
        if (!sn || !menuLateralFixo()) return;
        try { sessionStorage.setItem(CHAVE_ROLAGEM, String(Math.round(sn.scrollTop))); } catch (e) {}
    }
    function restaurarRolagem() {
        var sn = document.getElementById('mobile-sidenav');
        if (!sn || !menuLateralFixo()) return;
        var v = null;
        try { v = sessionStorage.getItem(CHAVE_ROLAGEM); } catch (e) {}
        if (v !== null) sn.scrollTop = parseInt(v, 10) || 0;
        var atual = sn.querySelector('a[aria-current="page"]');
        if (atual) {
            var r = atual.getBoundingClientRect(), s = sn.getBoundingClientRect();
            if (r.top < s.top || r.bottom > s.bottom) atual.scrollIntoView({block: 'center'});
        }
    }
    raiz.addEventListener('pagehide', guardarRolagem);
    document.addEventListener('click', function (e) {
        if (e.target && e.target.closest && e.target.closest('#mobile-sidenav a[href]')) guardarRolagem();
    }, true);

    function iniciar() { marcarAtual(); estrelas(); restaurarRolagem(); }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', iniciar);
    } else {
        iniciar();
    }
})(window);
