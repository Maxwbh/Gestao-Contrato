/*
 * Botões de processamento — padrão em docs/development/PADRAO_INTERFACE.md §1.
 *
 * Estados: pronto → processando → concluído ("✓ Pronto") ou erro (tremor) → pronto.
 *
 * 1) Formulário POST: automático. O botão clicado mostra o spinner e o texto de
 *    `data-processando` (ou o próprio rótulo) e o segundo envio é ignorado.
 *    - `data-processando="false"` no form ou no botão: desliga.
 *    - `data-download` no form: a resposta é um arquivo (a página não muda);
 *      o botão volta a ficar pronto depois de alguns segundos.
 *    - Formulário que o JavaScript da tela envia por fetch (preventDefault)
 *      não é tocado: a tela usa MsProcessamento.executar.
 *
 * 2) Link `<a data-processando="Abrindo…">`: mesmo efeito até a página trocar.
 *
 * 3) Operação em JavaScript:
 *      MsProcessamento.executar(botao, () => fetch(...).then(...), {
 *        texto: 'Gerando boletos…', longo: true,
 *      });
 *    A função devolve uma Promise; `false` (ou erro) conta como falha.
 *    Clique repetido enquanto processa é ignorado (devolve undefined).
 *    Fora do executar: iniciar(botao, opcoes), atualizar(botao, texto) e
 *    concluir(botao, sucesso) — sucesso false faz o tremor de erro.
 *
 * `data-processando-longo` (ou `longo: true`): passados 5 s, mostra
 * "Isso pode levar até 1 minuto. Não feche a página."
 */
(function () {
  'use strict';

  var AVISO_LONGO = 'Isso pode levar até 1 minuto. Não feche a página.';
  var ESPERA_LONGO = 5000;
  var DURACAO_PRONTO = 1500;
  var ESPERA_DOWNLOAD = 4000;

  function emProcesso(el) {
    return !!el && el.getAttribute('aria-busy') === 'true';
  }

  function ehCampo(el) {
    return el.tagName === 'INPUT';
  }

  function rotuloDe(el, texto) {
    if (texto && texto !== 'true') return texto;
    var t = (el.dataset.processando || '').trim();
    if (t && t !== 'true') return t;
    return ehCampo(el) ? el.value : el.textContent.trim();
  }

  function pintar(el, iconeHtml, texto) {
    if (ehCampo(el)) { el.value = texto; return; }
    el.innerHTML = iconeHtml + '<span class="ms-proc__texto"></span>';
    el.querySelector('.ms-proc__texto').textContent = texto;
  }

  function removerAviso(el) {
    if (el._msLongo) { clearTimeout(el._msLongo); el._msLongo = null; }
    if (el._msAviso) { el._msAviso.remove(); el._msAviso = null; }
  }

  /**
   * Põe o botão em processamento. `manterHabilitado` serve ao envio de
   * formulário: desabilitar o botão no submit tiraria o valor dele do POST.
   * Devolve false se ele já estava processando.
   */
  // O aviso entra abaixo da fileira de botões: dentro de um flex ou grid ele
  // viraria mais um item da fileira e empurraria os outros botões.
  function ancoraDoAviso(el) {
    var ancora = el;
    while (ancora.parentElement && ancora.parentElement !== document.body) {
      var d = getComputedStyle(ancora.parentElement).display;
      if (d.indexOf('flex') === -1 && d.indexOf('grid') === -1) break;
      ancora = ancora.parentElement;
    }
    return ancora;
  }

  function iniciar(el, opcoes) {
    if (!el || emProcesso(el)) return false;
    opcoes = opcoes || {};
    if (el._msRestaurar) { clearTimeout(el._msRestaurar); el._msRestaurar = null; }
    el._msOriginal = {
      html: ehCampo(el) ? el.value : el.innerHTML,
      desabilitado: !!el.disabled,
      largura: el.style.minWidth,
    };
    el.style.minWidth = el.offsetWidth + 'px';
    el.setAttribute('aria-busy', 'true');
    el.classList.remove('is-concluido', 'mov-tremor');
    el.classList.add('ms-proc', 'is-processando');
    pintar(el, '<span class="spinner-border spinner-border-sm ms-proc__spinner" aria-hidden="true"></span>',
           rotuloDe(el, opcoes.texto));
    if (el.tagName === 'A') el.setAttribute('aria-disabled', 'true');
    else if (!opcoes.manterHabilitado) el.disabled = true;

    var longo = opcoes.longo != null ? opcoes.longo : el.hasAttribute('data-processando-longo');
    if (longo) {
      el._msLongo = setTimeout(function () {
        var aviso = document.createElement('div');
        aviso.className = 'ms-proc__aviso';
        aviso.setAttribute('role', 'status');
        aviso.textContent = AVISO_LONGO;
        ancoraDoAviso(el).insertAdjacentElement('afterend', aviso);
        el._msAviso = aviso;
      }, ESPERA_LONGO);
    }
    return true;
  }

  /** Troca só o texto enquanto processa ("Iniciando serviço… 12s" → "Gerando…"). */
  function atualizar(el, texto) {
    if (!emProcesso(el)) return;
    var alvo = ehCampo(el) ? null : el.querySelector('.ms-proc__texto');
    if (alvo) alvo.textContent = texto; else if (ehCampo(el)) el.value = texto;
  }

  /** Volta ao estado pronto, sem animação. */
  function restaurar(el) {
    if (!el || !el._msOriginal) return;
    removerAviso(el);
    if (el._msRestaurar) { clearTimeout(el._msRestaurar); el._msRestaurar = null; }
    var o = el._msOriginal;
    if (ehCampo(el)) el.value = o.html; else el.innerHTML = o.html;
    el.disabled = o.desabilitado;
    el.style.minWidth = o.largura;
    el.removeAttribute('aria-busy');
    el.removeAttribute('aria-disabled');
    el.classList.remove('is-processando', 'is-concluido');
    el._msOriginal = null;
  }

  /** Fim do processamento: sucesso mostra "✓ Pronto"; falha treme e volta. */
  function concluir(el, sucesso, opcoes) {
    if (!el || !el._msOriginal) return;
    opcoes = opcoes || {};
    removerAviso(el);
    if (sucesso === false) {
      restaurar(el);
      el.classList.add('mov-tremor');
      el.addEventListener('animationend', function fim() {
        el.classList.remove('mov-tremor');
        el.removeEventListener('animationend', fim);
      });
      return;
    }
    el.classList.remove('is-processando');
    el.classList.add('is-concluido');
    pintar(el, '<i class="fas fa-check" aria-hidden="true"></i>', opcoes.texto || 'Pronto');
    el._msRestaurar = setTimeout(function () { restaurar(el); }, opcoes.duracao || DURACAO_PRONTO);
  }

  /** Executa `fn` com o botão em processamento; ignora clique repetido. */
  function executar(el, fn, opcoes) {
    if (!iniciar(el, opcoes)) return Promise.resolve(undefined);
    var resultado;
    try {
      resultado = Promise.resolve(fn());
    } catch (erro) {
      resultado = Promise.reject(erro);
    }
    return resultado.then(function (r) {
      concluir(el, r !== false, opcoes && opcoes.concluido);
      return r;
    }, function (erro) {
      concluir(el, false);
      throw erro;
    });
  }

  // ---------------------------------------------------------------- formulários
  function liberarFormulario(form, botao) {
    delete form.dataset.msEnviando;
    restaurar(botao);
  }

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!(form instanceof HTMLFormElement)) return;
    if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
    if (form.dataset.processando === 'false') return;
    if (form.dataset.msEnviando === '1') {   // segundo envio: ignorado
      e.preventDefault();
      return;
    }
    var botao = e.submitter || form.querySelector('[type="submit"]');
    // Depois dos outros tratadores: se algum cancelou o envio (fetch), a tela cuida.
    setTimeout(function () {
      if (e.defaultPrevented) return;
      form.dataset.msEnviando = '1';
      if (botao && botao.dataset.processando !== 'false') iniciar(botao, { manterHabilitado: true });
      var alvo = (form.getAttribute('target') || '').toLowerCase();
      if (form.hasAttribute('data-download') || (alvo && alvo !== '_self')) {
        setTimeout(function () { liberarFormulario(form, botao); }, ESPERA_DOWNLOAD);
      }
    }, 0);
  });

  // ---------------------------------------------------------------- links
  document.addEventListener('click', function (e) {
    var link = e.target.closest && e.target.closest('a[data-processando]');
    if (!link || link.dataset.processando === 'false') return;
    if (emProcesso(link)) { e.preventDefault(); return; }
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    iniciar(link);
    var alvo = (link.getAttribute('target') || '').toLowerCase();
    if (link.hasAttribute('download') || (alvo && alvo !== '_self')) {
      setTimeout(function () { restaurar(link); }, ESPERA_DOWNLOAD);
    }
  });

  // Voltar pelo histórico (cache do navegador): nada fica preso em processamento.
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    document.querySelectorAll('[aria-busy="true"].ms-proc').forEach(restaurar);
    document.querySelectorAll('form[data-ms-enviando]').forEach(function (f) {
      delete f.dataset.msEnviando;
    });
  });

  window.MsProcessamento = {
    iniciar: iniciar,
    atualizar: atualizar,
    concluir: concluir,
    restaurar: restaurar,
    executar: executar,
    emProcesso: emProcesso,
  };
})();
