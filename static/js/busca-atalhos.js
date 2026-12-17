/*
 * HU-27 / D29 — atalhos da busca global no computador.
 *
 * Ctrl+K (Cmd+K no Mac) e "/" abrem a busca; com a busca aberta, focam o campo.
 * Nenhum dos dois dispara enquanto o foco está num campo de texto (input de
 * texto, textarea, select ou área editável): ali a tecla é do usuário.
 * Dentro do próprio campo da busca, Ctrl+K fecha e "/" é só texto.
 * No celular a busca abre pelo botão da barra superior.
 */
(function (raiz) {
    'use strict';

    var TIPOS_NAO_TEXTO = ['button', 'submit', 'reset', 'checkbox', 'radio', 'range',
                           'color', 'file', 'image', 'hidden'];

    function emCampoDeTexto(el) {
        if (!el) return false;
        if (el.isContentEditable) return true;
        var tag = String(el.tagName || '').toUpperCase();
        if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
        if (tag !== 'INPUT') return false;
        var tipo = String((el.getAttribute && el.getAttribute('type')) || 'text').toLowerCase();
        return TIPOS_NAO_TEXTO.indexOf(tipo) === -1;
    }

    /** Decide o que fazer com a tecla: 'abrir', 'focar', 'fechar' ou null. */
    function acaoAtalhoBusca(e, buscaAberta, campoBusca) {
        if (!e || e.defaultPrevented || e.isComposing) return null;
        var tecla = String(e.key || '');
        var ctrlK = tecla.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey;
        // "/" sem modificador; Ctrl+Alt é o AltGr de alguns teclados (ABNT2 no Windows).
        var barra = tecla === '/' && !e.metaKey && (!e.ctrlKey || e.altKey);
        if (!ctrlK && !barra) return null;
        var alvo = e.target || null;
        if (campoBusca && alvo === campoBusca) {
            // Campo da busca com a caixa fechada (foco que ficou para trás) não é digitação.
            if (!buscaAberta) return 'abrir';
            return ctrlK ? 'fechar' : null;
        }
        if (emCampoDeTexto(alvo)) return null;
        return buscaAberta ? 'focar' : 'abrir';
    }

    raiz.gcAcaoAtalhoBusca = acaoAtalhoBusca;
    raiz.gcEmCampoDeTexto = emCampoDeTexto;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = { acaoAtalhoBusca: acaoAtalhoBusca, emCampoDeTexto: emCampoDeTexto };
    }
})(typeof window !== 'undefined' ? window : globalThis);
