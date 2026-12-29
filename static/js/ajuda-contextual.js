/*
 * UX35 — Ajuda contextual única do sistema (ⓘ ao lado do label).
 *
 * Fontes:
 *   1. help_text dos formulários Django/Crispy: `.form-text[data-ajuda]`
 *      (templates/bootstrap5/layout/help_text.html) vira um ⓘ ao lado do label;
 *      `data-ajuda="fixa"` mantém o texto visível abaixo do campo.
 *   2. Templates manuais: {% include "components/ajuda.html" %}.
 *
 * Comportamento: clique/toque abre e fecha; foco pelo teclado abre; no
 * desktop, passar o mouse abre; Esc, novo toque ou clique fora fecha. Uma
 * ajuda aberta por vez. Sem JavaScript, o texto continua visível.
 */
(function () {
    'use strict';

    var aberto = null;            // {raiz, btn, pop, modo: 'clique'|'foco'|'hover'}
    var devolvendoFoco = false;   // foco devolvido pelo Esc não reabre o balão
    var temHover = window.matchMedia && window.matchMedia('(hover: hover)').matches;
    var seq = 0;

    document.documentElement.classList.add('ajuda-js');

    // Balão em position:fixed, a partir do botão e preso à tela: não é
    // cortado por cards/modais com overflow escondido.
    function posicionar(pop, btn) {
        if (!btn) return;
        var b = btn.getBoundingClientRect();
        var margem = 8;
        var vw = document.documentElement.clientWidth;
        var vh = window.innerHeight;
        pop.style.maxWidth = Math.min(300, vw - 2 * margem) + 'px';
        var p = pop.getBoundingClientRect();
        var left = Math.min(Math.max(margem, b.left - 8), vw - margem - p.width);
        var top = b.bottom + 6;
        if (top + p.height > vh - margem && b.top - 6 - p.height >= margem) {
            top = b.top - 6 - p.height;   // sem espaço embaixo: abre para cima
        }
        pop.style.left = Math.max(margem, left) + 'px';
        pop.style.top = top + 'px';
    }

    function fechar(devolverFoco) {
        if (!aberto) return;
        var a = aberto;
        aberto = null;
        a.raiz.classList.remove('aberta');
        a.pop.classList.remove('ajuda-pop-aberta');
        a.raiz.appendChild(a.pop);   // volta para junto do campo
        a.btn.setAttribute('aria-expanded', 'false');
        if (devolverFoco) {
            devolvendoFoco = true;
            try { a.btn.focus(); } finally { devolvendoFoco = false; }
        }
    }

    function abrir(raiz, modo) {
        if (aberto && aberto.raiz !== raiz) fechar(false);
        var btn = raiz._ajudaBtn, pop = raiz._ajudaPop;
        if (!btn || !pop) return;
        raiz.classList.add('aberta');
        // No <body>: position:fixed não fica preso a modal/card com transform.
        document.body.appendChild(pop);
        pop.classList.add('ajuda-pop-aberta');
        btn.setAttribute('aria-expanded', 'true');
        aberto = { raiz: raiz, btn: btn, pop: pop, modo: modo };
        posicionar(pop, btn);
    }

    function ligar(raiz) {
        if (raiz.dataset.ajudaLigada) return;
        raiz.dataset.ajudaLigada = '1';
        var btn = raiz.querySelector('.ajuda-btn');
        var pop = raiz.querySelector('.ajuda-pop');
        if (!btn || !pop) return;
        raiz._ajudaBtn = btn;
        raiz._ajudaPop = pop;
        if (!pop.id) pop.id = 'ajuda-pop-' + (++seq);
        btn.setAttribute('aria-controls', pop.id);

        btn.addEventListener('click', function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (aberto && aberto.raiz === raiz && aberto.modo === 'clique') {
                fechar(false);
            } else {
                abrir(raiz, 'clique');
            }
        });
        btn.addEventListener('focus', function () {
            // foco por teclado; um clique logo em seguida promove a 'clique'
            if (devolvendoFoco) return;
            if (!aberto || aberto.raiz !== raiz) abrir(raiz, 'foco');
        });
        raiz.addEventListener('focusout', function (e) {
            if (aberto && aberto.raiz === raiz && !raiz.contains(e.relatedTarget)) fechar(false);
        });
        if (temHover) {
            raiz.addEventListener('mouseenter', function () {
                if (!aberto || aberto.raiz !== raiz) abrir(raiz, 'hover');
            });
            raiz.addEventListener('mouseleave', function () {
                if (aberto && aberto.raiz === raiz && aberto.modo === 'hover') fechar(false);
            });
        }
    }

    function textoDoLabel(label) {
        var t = '';
        label.childNodes.forEach(function (n) {
            if (n.nodeType === 3) t += n.textContent;
            else if (n.nodeType === 1 && !n.classList.contains('asteriskField')) t += n.textContent;
        });
        return t.replace(/\s+/g, ' ').trim();
    }

    // help_text do Crispy → ⓘ ao lado do label do campo.
    function converter(el) {
        if (el.dataset.ajudaPronta) return;
        el.dataset.ajudaPronta = '1';
        if (el.dataset.ajuda === 'fixa' || !el.textContent.trim()) return;
        var bloco = el.closest('[id^="div_"]') || el.closest('.mb-3, .form-check, .form-group');
        if (!bloco) return;
        // widget com attrs={'data-ajuda-fixa': ''}: aviso que fica visível
        if (bloco.querySelector('[data-ajuda-fixa]')) return;
        var label = bloco.querySelector('label.form-label, legend, label.form-check-label, label');
        if (!label) return;   // sem label: o texto fica visível

        var raiz = document.createElement('span');
        raiz.className = 'ajuda';
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'ajuda-btn';
        btn.setAttribute('aria-label', 'Ajuda: ' + (textoDoLabel(label) || 'campo'));
        btn.setAttribute('aria-expanded', 'false');
        btn.innerHTML = '<i class="fas fa-circle-info" aria-hidden="true"></i>';
        raiz.appendChild(btn);

        // O próprio elemento (com o id do aria-describedby) vira o balão.
        el.classList.remove('form-text');
        el.classList.add('ajuda-pop');
        el.setAttribute('role', 'tooltip');
        raiz.appendChild(el);
        if (label.tagName === 'LEGEND') {
            // <legend> precisa ser o 1º filho do fieldset: o ⓘ vai dentro dela.
            label.appendChild(raiz);
        } else {
            // Fora do <label> (botão dentro de label ativaria o campo), numa
            // linha flex com ele: o ⓘ fica ao lado, sem ocupar outra linha.
            var linha = document.createElement('div');
            linha.className = 'rotulo-com-ajuda';
            label.parentNode.insertBefore(linha, label);
            linha.appendChild(label);
            linha.appendChild(raiz);
        }
        label.classList.add('tem-ajuda');
        ligar(raiz);
    }

    // Include manual logo após o <label>: põe os dois numa linha flex, para o
    // ⓘ ficar ao lado do rótulo mesmo quando o label é display:block.
    function juntarAoRotulo(aj) {
        if (aj.dataset.ajudaJunta) return;
        aj.dataset.ajudaJunta = '1';
        var alvo = aj;
        var pai = aj.parentElement;
        if (pai && pai.tagName === 'SPAN' && pai.children.length === 1) alvo = pai;  // invólucro (ex.: d-none dinâmico)
        var rot = alvo.previousElementSibling;
        if (!rot || !(rot.tagName === 'LABEL' || rot.classList.contains('form-label'))) return;
        if (rot.parentElement && rot.parentElement.classList.contains('rotulo-com-ajuda')) return;
        var linha = document.createElement('div');
        linha.className = 'rotulo-com-ajuda';
        rot.parentNode.insertBefore(linha, rot);
        linha.appendChild(rot);
        linha.appendChild(alvo);
        rot.classList.add('tem-ajuda');
    }

    function iniciar(raiz) {
        raiz = raiz || document;
        raiz.querySelectorAll('.form-text[data-ajuda]').forEach(converter);
        raiz.querySelectorAll('.ajuda[data-ajuda-componente]').forEach(function (aj) {
            juntarAoRotulo(aj);
            ligar(aj);
        });
    }

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && aberto) {
            var voltar = aberto.modo !== 'hover';
            fechar(voltar);
        }
    });
    document.addEventListener('click', function (e) {
        if (aberto && !aberto.raiz.contains(e.target) && !aberto.pop.contains(e.target)) fechar(false);
    });
    window.addEventListener('resize', function () { if (aberto) posicionar(aberto.pop, aberto.btn); });
    window.addEventListener('scroll', function () { if (aberto) posicionar(aberto.pop, aberto.btn); }, true);

    window.AjudaContextual = { iniciar: iniciar, fechar: fechar };

    function observar() {
        iniciar(document);
        // Modais e trechos carregados depois (fetch) também ganham a ajuda.
        if (window.MutationObserver) {
            new MutationObserver(function (lista) {
                lista.forEach(function (m) {
                    m.addedNodes.forEach(function (n) {
                        if (n.nodeType === 1) iniciar(n.parentNode || n);
                    });
                });
            }).observe(document.body, { childList: true, subtree: true });
        }
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', observar);
    else observar();
})();
