/*
 * Barreira visual da permissão de escrita (decisão de 30/12/2026).
 *
 * Botão de editar/excluir de quem só tem leitura fica visível, em cinza, com
 * aria-disabled="true" e data-somente-leitura="<motivo>" (tag
 * {% somente_leitura obj 'editar' %} no template, ou MsPermissao.attrs() nas grades
 * em JS). Aqui o clique, o Enter/Espaço e o envio de formulário por ele são
 * bloqueados e o motivo aparece num aviso. A barreira de execução é do servidor:
 * isto só evita a ida e volta até a recusa.
 */
(function () {
  'use strict';

  var SELETOR = '[data-somente-leitura]';
  var MENSAGEM = {
    editar: 'Somente leitura: seu acesso a esta imobiliária não permite editar.',
    excluir: 'Somente leitura: seu acesso a esta imobiliária não permite excluir.',
  };

  function avisar(el) {
    var msg = el.getAttribute('data-somente-leitura') || MENSAGEM.editar;
    if (window.MsAvisos) window.MsAvisos.toast(msg, 'alerta');
  }

  function bloquear(e, el) {
    e.preventDefault();
    e.stopImmediatePropagation();
    avisar(el);
  }

  // Captura: vem antes dos onclick e dos listeners das telas
  document.addEventListener('click', function (e) {
    var el = e.target.closest && e.target.closest(SELETOR);
    if (el) bloquear(e, el);
  }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var el = e.target.closest && e.target.closest(SELETOR);
    if (el) bloquear(e, el);
  }, true);
  document.addEventListener('submit', function (e) {
    var el = e.submitter && e.submitter.closest(SELETOR);
    if (el) bloquear(e, el);
  }, true);

  function escapar(s) {
    return String(s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  }

  window.MsPermissao = {
    // Para as grades montadas em JS: `<a … ${MsPermissao.attrs(d.pode_editar)}>`
    attrs: function (permitido, acao) {
      if (permitido !== false) return '';
      return ' aria-disabled="true" data-somente-leitura="' + escapar(MENSAGEM[acao || 'editar']) + '"';
    },
  };
})();
