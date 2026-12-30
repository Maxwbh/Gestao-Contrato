/*
 * Padrão de interface §4 — dicas (docs/development/PADRAO_INTERFACE.md).
 *
 * Dica leve no padrão da marca, gerada a partir do `title` que a tela já tem; num
 * botão ou link só com ícone, a partir do `aria-label`. Não precisa iniciar nada: vale
 * para elementos criados depois do carregamento.
 *
 * - Aparece com o mouse ou com o foco do teclado, depois de ~300 ms; Esc fecha.
 * - Some ao sair, ao clicar e ao rolar a página. No toque não aparece.
 * - O `title` vira `data-ms-dica` (para o navegador não mostrar a dica dele em
 *   cima); se o elemento não tiver outro nome, o texto vira `aria-label`. Enquanto a
 *   dica está visível, ela descreve o elemento (`aria-describedby`).
 */
(function () {
  'use strict';

  var ATRASO = 300;
  var MARGEM = 8;
  var dica, alvo, tempo;

  function elementoDaDica() {
    if (dica) return dica;
    dica = document.createElement('div');
    dica.id = 'msDica';
    dica.className = 'ms-dica';
    dica.setAttribute('role', 'tooltip');
    dica.hidden = true;
    document.body.appendChild(dica);
    return dica;
  }

  function soIcone(el) {
    return !(el.textContent || '').trim() && !!el.querySelector('i, svg');
  }

  function temNome(el) {
    return el.hasAttribute('aria-label') || el.hasAttribute('aria-labelledby') ||
      !!(el.textContent || '').trim() || (el.labels && el.labels.length > 0) ||
      (el.tagName === 'IMG' && el.alt);
  }

  // Texto da dica do elemento (ou null). Converte o title na primeira vez.
  function textoDe(el) {
    // Botão desativado por permissão: a dica diz o motivo (ms-permissao.js)
    if (el.hasAttribute('data-somente-leitura')) {
      if (el.hasAttribute('title')) {
        var original = el.getAttribute('title').trim();
        if (!temNome(el)) el.setAttribute('aria-label', original);
        // Guarda a dica original para quando o botão voltar a ser permitido
        if (original) el.setAttribute('data-ms-dica', original);
        el.removeAttribute('title');
      }
      return el.getAttribute('data-somente-leitura');
    }
    if (el.hasAttribute('title')) {
      var t = el.getAttribute('title').trim();
      el.removeAttribute('title');
      if (!t) return null;
      el.setAttribute('data-ms-dica', t);
      // Nome vindo do title acompanha as trocas que o JS da tela fizer depois
      if (el.hasAttribute('data-ms-dica-nome') || !temNome(el)) {
        el.setAttribute('aria-label', t);
        el.setAttribute('data-ms-dica-nome', '');
      }
    }
    if (el.hasAttribute('data-ms-dica')) return el.getAttribute('data-ms-dica');
    if ((el.matches('button, a[href], [role="button"]')) && soIcone(el) && el.getAttribute('aria-label')) {
      return el.getAttribute('aria-label');
    }
    return null;
  }

  function candidato(no) {
    if (!no || !no.closest) return null;
    var el = no.closest('[data-somente-leitura], [title], [data-ms-dica], button[aria-label], a[aria-label], [role="button"][aria-label]');
    if (!el || el === document.body || el.closest('.ms-dica')) return null;
    // O menu lateral recolhido tem a dica própria (data-rotulo, base.html)
    if (el.hasAttribute('data-rotulo')) return null;
    if (el.tagName === 'IFRAME' || el.tagName === 'svg' || el.closest('svg')) return null;
    return el;
  }

  function posicionar(el) {
    var d = elementoDaDica();
    var r = el.getBoundingClientRect();
    var w = d.offsetWidth, h = d.offsetHeight;
    var vw = document.documentElement.clientWidth;
    var acima = r.top - h - MARGEM >= 0;
    var top = acima ? r.top - h - MARGEM : r.bottom + MARGEM;
    var left = Math.max(MARGEM, Math.min(r.left + r.width / 2 - w / 2, vw - w - MARGEM));
    d.style.top = (top + window.scrollY) + 'px';
    d.style.left = (left + window.scrollX) + 'px';
    d.setAttribute('data-lado', acima ? 'acima' : 'abaixo');
  }

  function mostrar(el) {
    var texto = textoDe(el);
    if (!texto) return;
    var d = elementoDaDica();
    d.textContent = texto;
    d.hidden = false;
    posicionar(el);
    requestAnimationFrame(function () { if (alvo === el) d.classList.add('is-visivel'); });
    // Dica que só repete o nome não precisa ser lida duas vezes
    if (texto !== el.getAttribute('aria-label')) {
      var ids = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
      if (ids.indexOf('msDica') === -1) { ids.push('msDica'); el.setAttribute('aria-describedby', ids.join(' ')); }
    }
    alvo = el;
  }

  function esconder() {
    clearTimeout(tempo);
    if (!dica || !alvo) { alvo = null; return; }
    var ids = (alvo.getAttribute('aria-describedby') || '').split(/\s+/).filter(function (i) { return i && i !== 'msDica'; });
    if (ids.length) alvo.setAttribute('aria-describedby', ids.join(' '));
    else alvo.removeAttribute('aria-describedby');
    dica.classList.remove('is-visivel');
    dica.hidden = true;
    alvo = null;
  }

  function agendar(el) {
    if (el === alvo) return;
    esconder();
    textoDe(el);  // tira o title já, antes que o navegador mostre a dica dele
    tempo = setTimeout(function () { mostrar(el); }, ATRASO);
  }

  document.addEventListener('pointerover', function (e) {
    if (e.pointerType === 'touch') return;
    var el = candidato(e.target);
    if (el) agendar(el);
  });
  document.addEventListener('pointerout', function (e) {
    var el = candidato(e.target);
    if (!el) return;
    if (e.relatedTarget && el.contains(e.relatedTarget)) return;
    if (el === alvo || !alvo) esconder();
  });
  document.addEventListener('focusin', function (e) {
    var el = candidato(e.target);
    // Só o próprio elemento focado (não um contêiner com title em volta do campo)
    if (el && el === e.target) agendar(el);
  });
  document.addEventListener('focusout', esconder);
  document.addEventListener('pointerdown', esconder, true);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && alvo) { esconder(); }
  });
  window.addEventListener('scroll', esconder, true);

  window.MsDicas = { mostrar: mostrar, esconder: esconder };
})();
