/*
 * HU-27 / D31 — ao sair, os recentes da busca (localStorage) são apagados
 * deste navegador, seja o "Sair" um link, um formulário (POST) ou um botão
 * com `formaction`. Os favoritos ficam no servidor, por usuário (4ª revisão de
 * UX, P2), e continuam depois de sair; as chaves antigas de favoritos deste
 * navegador (`gc_nav_fav_*`), se ainda existirem, também são apagadas.
 *
 * Duas camadas, independentes do elemento usado para sair:
 *  1. No navegador: um único ouvinte de `click` e um de `submit` no documento
 *     (fase de captura) reconhecem o destino de saída pelo endereço — href do
 *     link, action do formulário ou formaction do botão — e limpam na hora.
 *  2. No servidor: a view de saída grava o marcador `gc_saiu` (cookie curto,
 *     sem dado pessoal). A página seguinte (login) limpa e apaga o marcador —
 *     cobre a saída que não passou por um clique (ex.: atalho, script).
 *
 * São apagadas todas as chaves `gc_nav_fav_*` e `gc_nav_rec_*` deste
 * navegador (de qualquer usuário que tenha entrado nele).
 */
(function (raiz) {
    'use strict';

    var PREFIXOS = ['gc_nav_fav_', 'gc_nav_rec_'];
    var MARCADOR = 'gc_saiu';

    function limparNavegacao(storage) {
        if (!storage) return 0;
        var remover = [];
        try {
            for (var i = 0; i < storage.length; i++) {
                var k = storage.key(i);
                if (!k) continue;
                for (var j = 0; j < PREFIXOS.length; j++) {
                    if (k.indexOf(PREFIXOS[j]) === 0) { remover.push(k); break; }
                }
            }
            remover.forEach(function (k) { storage.removeItem(k); });
        } catch (e) { /* armazenamento bloqueado: nada a limpar */ }
        return remover.length;
    }

    function caminho(url, base) {
        try { return new URL(url, base).pathname; } catch (e) { return null; }
    }

    function atributo(el, nome) {
        return (el && el.getAttribute && el.getAttribute(nome)) || '';
    }

    /**
     * True se o elemento (ou o link/formulário que o contém) leva à saída.
     * `submitter` é o botão que enviou o formulário, quando houver.
     */
    function ehSaida(el, urlSaida, base, submitter) {
        var alvo = caminho(urlSaida, base);
        if (!alvo) return false;
        var no = el;
        while (no && no.tagName) {
            var tag = String(no.tagName).toUpperCase();
            if (tag === 'A') return caminho(atributo(no, 'href') || base, base) === alvo;
            if (tag === 'FORM') {
                var acao = atributo(submitter, 'formaction') || atributo(no, 'action') || base;
                return caminho(acao, base) === alvo;
            }
            no = no.parentNode;
        }
        return false;
    }

    function temMarcador(doc) {
        var cookies = String((doc && doc.cookie) || '').split(';');
        for (var i = 0; i < cookies.length; i++) {
            if (cookies[i].trim().indexOf(MARCADOR + '=') === 0) return true;
        }
        return false;
    }

    /** Liga a limpeza no documento. Retorna true se havia o marcador do servidor. */
    function instalarLimpezaNaSaida(doc, storage, urlSaida, base) {
        var marcado = temMarcador(doc);
        if (marcado) {
            limparNavegacao(storage);
            try { doc.cookie = MARCADOR + '=; Max-Age=0; path=/; SameSite=Lax'; } catch (e) {}
        }
        doc.addEventListener('click', function (e) {
            if (ehSaida(e.target, urlSaida, base)) limparNavegacao(storage);
        }, true);
        doc.addEventListener('submit', function (e) {
            if (ehSaida(e.target, urlSaida, base, e.submitter)) limparNavegacao(storage);
        }, true);
        return marcado;
    }

    var api = {
        limparNavegacao: limparNavegacao,
        ehSaida: ehSaida,
        temMarcador: temMarcador,
        instalarLimpezaNaSaida: instalarLimpezaNaSaida,
        MARCADOR: MARCADOR,
    };
    raiz.gcSaida = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
