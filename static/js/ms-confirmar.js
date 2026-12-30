/*
 * Padrão de interface §2 — confirmação (docs/development/PADRAO_INTERFACE.md).
 *
 * Um diálogo só para o sistema e o portal, no lugar do confirm() do navegador.
 *
 * Por atributo, sem código na tela:
 *   <form method="post" data-confirmar="As parcelas em aberto também serão canceladas."
 *         data-confirmar-titulo="Excluir contrato CTR-0001?"
 *         data-confirmar-botao="Excluir contrato" data-confirmar-destrutivo>
 *   O atributo pode ficar no <form> ou no botão de envio (o do botão vale primeiro).
 *   Em <a data-confirmar ...> a navegação só acontece depois do sim;
 *   com data-confirmar-metodo="post" o link vira um POST com o token CSRF.
 *
 * Por função (devolve uma Promise com true ou false):
 *   if (!(await MsConfirmar.perguntar({
 *       titulo: 'Cancelar 12 boletos?',
 *       mensagem: 'Os boletos deixam de valer no banco. Não dá para desfazer.',
 *       confirmar: 'Cancelar 12 boletos', destrutivo: true,
 *       resumo: [['Boletos', '12'], ['Total', 'R$ 8.400,00']],
 *   }))) return;
 *
 * Campo de texto opcional (ex.: motivo): passe `campo: {rotulo: 'Motivo (opcional)'}`;
 * depois do sim, o texto digitado fica em `opcoes.campo.valor`.
 *
 * Regras: o botão de confirmar diz a ação; nas destrutivas é vermelho e o foco
 * começa em "Cancelar"; Esc cancela; Enter só confirma com o foco no botão.
 */
(function () {
  'use strict';

  var dialogo = null;
  var pendente = null;
  var campoAtual = null;
  var seq = 0;

  function el(tag, classe, texto) {
    var e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto != null) e.textContent = texto;
    return e;
  }

  function montar() {
    if (dialogo) return dialogo;
    var id = 'msConfirmar' + (++seq);
    dialogo = el('dialog', 'ms-confirmar');
    dialogo.setAttribute('aria-labelledby', id + 'Titulo');
    dialogo.setAttribute('aria-describedby', id + 'Mensagem');
    var form = el('form');
    form.method = 'dialog';
    var titulo = el('h2', 'ms-confirmar__titulo');
    titulo.id = id + 'Titulo';
    var mensagem = el('p', 'ms-confirmar__mensagem');
    mensagem.id = id + 'Mensagem';
    var resumo = el('dl', 'ms-confirmar__resumo');
    var campo = el('label', 'ms-confirmar__campo');
    campo.appendChild(el('span', 'ms-confirmar__campo-rotulo'));
    var texto = el('textarea', 'form-control');
    texto.rows = 3;
    texto.maxLength = 500;
    campo.appendChild(texto);
    var rodape = el('div', 'ms-confirmar__rodape');
    var cancelar = el('button', 'btn btn-secondary ms-confirmar__cancelar');
    cancelar.value = 'nao';
    var confirmar = el('button', 'btn ms-confirmar__confirmar');
    confirmar.value = 'sim';
    rodape.appendChild(cancelar);
    rodape.appendChild(confirmar);
    form.appendChild(titulo);
    form.appendChild(mensagem);
    form.appendChild(resumo);
    form.appendChild(campo);
    form.appendChild(rodape);
    dialogo.appendChild(form);
    // Clique fora do quadro cancela, como o Esc
    dialogo.addEventListener('click', function (ev) {
      if (ev.target === dialogo) dialogo.close('nao');
    });
    dialogo.addEventListener('close', function () {
      var r = pendente;
      pendente = null;
      var sim = dialogo.returnValue === 'sim';
      if (sim && campoAtual) campoAtual.valor = dialogo.querySelector('.ms-confirmar__campo textarea').value.trim();
      campoAtual = null;
      if (r) r(sim);
    });
    document.body.appendChild(dialogo);
    return dialogo;
  }

  function perguntar(opcoes) {
    opcoes = opcoes || {};
    var d = montar();
    if (pendente) { var antigo = pendente; pendente = null; antigo(false); if (d.open) d.close('nao'); }
    d.returnValue = '';
    d.querySelector('.ms-confirmar__titulo').textContent = opcoes.titulo || 'Confirmar?';
    var msg = d.querySelector('.ms-confirmar__mensagem');
    msg.textContent = opcoes.mensagem || '';
    msg.hidden = !opcoes.mensagem;
    var resumo = d.querySelector('.ms-confirmar__resumo');
    resumo.innerHTML = '';
    (opcoes.resumo || []).forEach(function (par) {
      resumo.appendChild(el('dt', null, par[0]));
      resumo.appendChild(el('dd', null, par[1]));
    });
    resumo.hidden = !resumo.children.length;
    var campo = d.querySelector('.ms-confirmar__campo');
    campoAtual = opcoes.campo || null;
    campo.hidden = !campoAtual;
    campo.querySelector('.ms-confirmar__campo-rotulo').textContent = campoAtual ? (campoAtual.rotulo || '') : '';
    campo.querySelector('textarea').value = campoAtual ? (campoAtual.valor || '') : '';
    var destrutivo = !!opcoes.destrutivo;
    d.classList.toggle('ms-confirmar--destrutivo', destrutivo);
    var cancelar = d.querySelector('.ms-confirmar__cancelar');
    cancelar.textContent = opcoes.cancelar || 'Cancelar';
    var confirmar = d.querySelector('.ms-confirmar__confirmar');
    confirmar.textContent = opcoes.confirmar || 'Confirmar';
    confirmar.className = 'btn ms-confirmar__confirmar ' + (destrutivo ? 'btn-danger' : 'btn-primary');
    return new Promise(function (resolve) {
      pendente = resolve;
      if (typeof d.showModal === 'function') {
        d.showModal();
        (destrutivo ? cancelar : confirmar).focus();
      } else {
        // Navegador sem <dialog>: cai no confirm(), que ao menos protege a ação
        pendente = null;
        resolve(window.confirm((opcoes.titulo || '') + '\n\n' + (opcoes.mensagem || '')));
      }
    });
  }

  function tokenCsrf() {
    var campo = document.querySelector('input[name=csrfmiddlewaretoken]');
    if (campo && campo.value) return campo.value;
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  // POST para a URL com o token CSRF (ex.: exclusão confirmada)
  function postar(url, campos) {
    var form = el('form');
    form.method = 'post';
    form.action = url;
    form.hidden = true;
    var dados = Object.assign({ csrfmiddlewaretoken: tokenCsrf() }, campos || {});
    Object.keys(dados).forEach(function (k) {
      var i = el('input');
      i.type = 'hidden';
      i.name = k;
      i.value = dados[k];
      form.appendChild(i);
    });
    document.body.appendChild(form);
    form.submit();
  }

  // Exclusão: "Excluir imóvel Quadra 1, Lote 2?" → botão "Excluir imóvel"
  function excluir(opcoes) {
    var tipo = opcoes.tipo || 'registro';
    return perguntar({
      titulo: 'Excluir ' + tipo + (opcoes.nome ? ' "' + opcoes.nome + '"' : '') + '?',
      mensagem: opcoes.mensagem || 'Não dá para desfazer.',
      confirmar: opcoes.confirmar || 'Excluir ' + tipo,
      destrutivo: true,
    }).then(function (sim) {
      if (sim && opcoes.url) postar(opcoes.url);
      return sim;
    });
  }

  function opcoesDe(primeiro, segundo) {
    function ler(nome) {
      if (primeiro && primeiro.hasAttribute(nome)) return primeiro.getAttribute(nome);
      if (segundo && segundo.hasAttribute(nome)) return segundo.getAttribute(nome);
      return null;
    }
    return {
      mensagem: ler('data-confirmar'),
      titulo: ler('data-confirmar-titulo'),
      confirmar: ler('data-confirmar-botao'),
      destrutivo: ler('data-confirmar-destrutivo') !== null,
      metodo: (ler('data-confirmar-metodo') || '').toLowerCase(),
    };
  }

  // Formulários: pergunta antes do envio; no sim, reenvia pelo mesmo botão
  document.addEventListener('submit', function (ev) {
    var form = ev.target;
    var botao = ev.submitter || null;
    var alvo = botao && botao.hasAttribute('data-confirmar') ? botao
      : (form.hasAttribute && form.hasAttribute('data-confirmar') ? form : null);
    if (!alvo) return;
    if (form._msConfirmado) { form._msConfirmado = false; return; }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    perguntar(opcoesDe(botao, form)).then(function (sim) {
      if (!sim) return;
      form._msConfirmado = true;
      if (typeof form.requestSubmit === 'function') form.requestSubmit(botao || undefined);
      else form.submit();
    });
  }, true);

  // Links e botões soltos com data-confirmar
  document.addEventListener('click', function (ev) {
    var alvo = ev.target.closest && ev.target.closest('a[data-confirmar], button[type=button][data-confirmar]');
    if (!alvo) return;
    if (alvo._msConfirmado) { alvo._msConfirmado = false; return; }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    var op = opcoesDe(alvo);
    perguntar(op).then(function (sim) {
      if (!sim) return;
      var url = alvo.getAttribute('href') || alvo.getAttribute('data-url');
      if (alvo.tagName === 'A' && url && op.metodo === 'post') return postar(url);
      if (alvo.tagName === 'A' && url) { window.location.href = url; return; }
      alvo._msConfirmado = true;  // botão: repete o clique, agora confirmado
      alvo.click();
    });
  }, true);

  window.MsConfirmar = { perguntar: perguntar, excluir: excluir, postar: postar };
  // Nome antigo usado nas listas (antes havia uma cópia por tela)
  window.confirmarExclusao = function (nome, url, opcoes) {
    return excluir(Object.assign({ nome: nome, url: url }, opcoes || {}));
  };
})();
