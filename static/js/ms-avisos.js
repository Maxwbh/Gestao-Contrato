/*
 * Padrão de interface §3 — avisos (docs/development/PADRAO_INTERFACE.md).
 *
 *   MsAvisos.toast('12 boletos gerados.', 'sucesso')    // sucesso | info | alerta | erro
 *   MsAvisos.erro('Falha ao registrar no banco: …')     // erro já tratado: modal de erro, só OK
 *   MsAvisos.erro('Erro de conexão: …', {tecnico: true}) // não tratado: modal com "Copiar"
 *   MsAvisos.erroCampo(campo, 'CPF inválido.')         // abaixo do campo, campo marcado
 *
 * Toast: no canto, no máximo 3 empilhados (o mais antigo sai), duração pelo tamanho
 * do texto (4 a 8 s), pausa com o mouse ou o foco em cima, região aria-live.
 * O texto entra como texto (nunca como HTML). Nomes antigos aceitos: success,
 * warning, danger, error. window.showToast continua valendo e chama este toast.
 */
(function () {
  'use strict';

  var MAXIMO = 3;
  var TIPOS = {
    sucesso: { classe: 'sucesso', icone: 'fa-check-circle', rotulo: 'Sucesso' },
    info: { classe: 'info', icone: 'fa-info-circle', rotulo: 'Informação' },
    alerta: { classe: 'alerta', icone: 'fa-exclamation-triangle', rotulo: 'Atenção' },
    erro: { classe: 'erro', icone: 'fa-times-circle', rotulo: 'Erro' },
  };
  var SINONIMOS = { success: 'sucesso', warning: 'alerta', danger: 'erro', error: 'erro', primary: 'info' };

  function tipoDe(t) {
    t = SINONIMOS[t] || t;
    return TIPOS[t] ? t : 'info';
  }

  // Mensagem do servidor com tags vira texto (análise inerte: <template> não executa nada)
  function texto(msg) {
    msg = msg == null ? '' : String(msg);
    if (!/<[a-z!/]/i.test(msg)) return msg;
    var t = document.createElement('template');
    t.innerHTML = msg.replace(/<br\s*\/?>/gi, '\n');
    return t.content.textContent;
  }

  // Uma região só; o erro é anunciado na hora pelo role="alert" do próprio aviso
  function regiao() {
    var r = document.getElementById('msAvisos');
    if (r) return r;
    r = document.createElement('div');
    r.id = 'msAvisos';
    r.className = 'ms-avisos';
    r.setAttribute('aria-live', 'polite');
    document.body.appendChild(r);
    return r;
  }

  function fechar(el) {
    if (!el || el._msFechando) return;
    el._msFechando = true;
    clearTimeout(el._msTempo);
    el.classList.add('is-saindo');
    var feito = function () { if (el.parentNode) el.parentNode.removeChild(el); };
    el.addEventListener('animationend', feito);
    setTimeout(feito, 400);  // sem animação (movimento reduzido), sai mesmo assim
  }

  function toast(mensagem, tipo, duracao) {
    tipo = tipoDe(tipo);
    var msg = texto(mensagem);
    if (!msg) return null;
    var info = TIPOS[tipo];
    // Erro fica até a pessoa fechar e é anunciado na hora
    var persistente = tipo === 'erro' && !duracao;
    var r = regiao();
    var todos = document.querySelectorAll('.ms-aviso:not(.is-saindo)');
    for (var i = 0; i <= todos.length - MAXIMO; i++) fechar(todos[i]);

    var el = document.createElement('div');
    el.className = 'ms-aviso ms-aviso--' + info.classe;
    if (tipo === 'erro') el.setAttribute('role', 'alert');
    var icone = document.createElement('i');
    icone.className = 'fas ' + info.icone + ' ms-aviso__icone';
    icone.setAttribute('aria-hidden', 'true');
    var corpo = document.createElement('div');
    corpo.className = 'ms-aviso__texto';
    var sr = document.createElement('span');
    sr.className = 'visually-hidden';
    sr.textContent = info.rotulo + ': ';
    corpo.appendChild(sr);
    corpo.appendChild(document.createTextNode(msg));
    var x = document.createElement('button');
    x.type = 'button';
    x.className = 'ms-aviso__fechar';
    x.setAttribute('aria-label', 'Fechar aviso');
    x.innerHTML = '<i class="fas fa-times" aria-hidden="true"></i>';
    x.addEventListener('click', function () { fechar(el); });
    el.appendChild(icone);
    el.appendChild(corpo);
    el.appendChild(x);
    r.appendChild(el);

    if (!persistente) {
      var ms = duracao || Math.min(8000, Math.max(4000, msg.length * 60));
      var resta = ms;
      var inicio;
      var correr = function () { inicio = Date.now(); el._msTempo = setTimeout(function () { fechar(el); }, resta); };
      var pausar = function () { clearTimeout(el._msTempo); resta = Math.max(1500, resta - (Date.now() - inicio)); };
      el.addEventListener('mouseenter', pausar);
      el.addEventListener('mouseleave', correr);
      el.addEventListener('focusin', pausar);
      el.addEventListener('focusout', correr);
      correr();
    }
    return el;
  }

  // Erro: no sistema vai para o modal de erro (base.html); no portal e nas páginas
  // avulsas, que não têm o modal, vira um toast de erro que fica até ser fechado.
  function erro(mensagem, opcoes) {
    opcoes = opcoes || {};
    if (typeof window.showErrorModal === 'function' && document.getElementById('errorModal')) {
      window.showErrorModal(texto(mensagem), opcoes.titulo || null, { tecnico: !!opcoes.tecnico });
      return;
    }
    toast(mensagem, 'erro');
  }

  function erroCampo(campo, mensagem) {
    if (typeof campo === 'string') campo = document.getElementById(campo) || document.querySelector(campo);
    if (!campo) { toast(mensagem, 'alerta'); return; }
    campo.classList.add('is-invalid');
    campo.setAttribute('aria-invalid', 'true');
    var id = (campo.id || campo.name || 'campo') + 'MsErro';
    var fb = document.getElementById(id);
    if (!fb) {
      fb = document.createElement('div');
      fb.id = id;
      fb.className = 'invalid-feedback d-block';
      var ancora = campo.closest('.input-group') || campo;
      ancora.insertAdjacentElement('afterend', fb);
    }
    fb.textContent = texto(mensagem);
    var descr = (campo.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean);
    if (descr.indexOf(id) === -1) { descr.push(id); campo.setAttribute('aria-describedby', descr.join(' ')); }
    campo.focus();
    var limpar = function () {
      campo.classList.remove('is-invalid');
      campo.removeAttribute('aria-invalid');
      if (fb.parentNode) fb.parentNode.removeChild(fb);
      campo.removeEventListener('input', limpar);
      campo.removeEventListener('change', limpar);
    };
    campo.addEventListener('input', limpar);
    campo.addEventListener('change', limpar);
  }

  // Aviso que precisa sobreviver a um location.reload() ou a um redirecionamento:
  // fica na sessão do navegador e aparece na próxima página.
  var CHAVE = 'msAvisosPendentes';
  function aposRecarregar(mensagem, tipo, duracao) {
    try {
      var lista = JSON.parse(sessionStorage.getItem(CHAVE) || '[]');
      lista.push({ texto: texto(mensagem), tipo: tipo || 'info', duracao: duracao || null });
      sessionStorage.setItem(CHAVE, JSON.stringify(lista.slice(-MAXIMO)));
    } catch (e) {
      toast(mensagem, tipo, duracao);  // sem sessionStorage: mostra já
    }
  }
  function pendentes() {
    var lista = [];
    try {
      lista = JSON.parse(sessionStorage.getItem(CHAVE) || '[]');
      sessionStorage.removeItem(CHAVE);
    } catch (e) { lista = []; }
    return lista;
  }

  window.MsAvisos = { toast: toast, erro: erro, erroCampo: erroCampo, aposRecarregar: aposRecarregar };

  // Nome antigo: erro continua indo para o modal de erro
  window.showToast = function (mensagem, tipo, duracao) {
    if (tipoDe(tipo) === 'erro') { erro(mensagem); return null; }
    return toast(mensagem, tipo, duracao);
  };

  // Mensagens do Django (templates/includes/_mensagens.html): mesma tabela dos avisos
  function mensagensDoServidor() {
    var lista = pendentes();
    var caixa = document.getElementById('ms-mensagens');
    if (caixa) {
      lista = lista.concat(Array.prototype.map.call(caixa.querySelectorAll('[data-tipo]'), function (p) {
        return { tipo: p.getAttribute('data-tipo'), texto: p.textContent.trim() };
      }));
      caixa.parentNode.removeChild(caixa);
    }
    lista.forEach(function (m) {
      if (tipoDe(m.tipo) === 'erro') erro(m.texto);
      else toast(m.texto, m.tipo, m.duracao);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mensagensDoServidor);
  else mensagensDoServidor();
})();
