// Padrão de interface §3 — teste de navegador do static/js/ms-avisos.js.
// Uso: node ms_avisos_e2e.js <raiz-do-projeto>. Imprime um JSON com as medições;
// as asserções ficam em tests/unit/test_avisos.py.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const raiz = process.argv[2];

const PAGINA = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/css/movimento.css">
<link rel="stylesheet" href="/static/css/componentes.css"></head><body>
<div id="ms-mensagens"><p data-tipo="success">Contrato salvo.</p><p data-tipo="warning">Confira o índice.</p></div>
<label for="cpf">CPF</label><input id="cpf" name="cpf">
<script src="/static/js/ms-avisos.js"></script>
</body></html>`;

(async () => {
  const navegador = await chromium.launch();
  const pagina = await navegador.newPage();
  const erros = [];
  pagina.on('pageerror', e => erros.push(e.message));
  const nativos = [];
  pagina.on('dialog', async d => { nativos.push(d.message()); await d.dismiss(); });
  await pagina.route('**/*', async rota => {
    const url = new URL(rota.request().url());
    if (url.pathname === '/teste') return rota.fulfill({ contentType: 'text/html; charset=utf-8', body: PAGINA });
    if (url.pathname.startsWith('/static/')) {
      return rota.fulfill({
        body: fs.readFileSync(path.join(raiz, url.pathname)),
        contentType: url.pathname.endsWith('.css') ? 'text/css; charset=utf-8' : 'text/javascript; charset=utf-8',
      });
    }
    return rota.fulfill({ status: 404, body: '' });
  });
  await pagina.goto('http://teste.local/teste');
  await pagina.waitForTimeout(100);
  const saida = {};

  // 1) Mensagens do Django viraram toasts, na ordem, e a lista sumiu da página
  saida.django = await pagina.evaluate(() => ({
    textos: [...document.querySelectorAll('.ms-aviso .ms-aviso__texto')].map(e => e.textContent),
    classes: [...document.querySelectorAll('.ms-aviso')].map(e => e.className),
    lista: !!document.getElementById('ms-mensagens'),
    regiao: document.getElementById('msAvisos').getAttribute('aria-live'),
  }));

  // 2) No máximo 3 empilhados; HTML vira texto; erro com role="alert" e sem prazo
  saida.pilha = await pagina.evaluate(async () => {
    MsAvisos.toast('<img src=x onerror="window.xss=1"><b>Negrito</b>', 'info');
    MsAvisos.toast('Quarto aviso', 'sucesso');
    MsAvisos.toast('Falhou', 'erro');
    await new Promise(r => setTimeout(r, 500));
    const vivos = [...document.querySelectorAll('.ms-aviso:not(.is-saindo)')];
    return {
      quantos: vivos.length,
      htmlComoTexto: vivos.some(e => e.textContent.includes('Negrito') && !e.querySelector('b, img')),
      xss: !!window.xss,
      erroRole: document.querySelector('.ms-aviso--erro').getAttribute('role'),
      fecharRotulo: document.querySelector('.ms-aviso__fechar').getAttribute('aria-label'),
    };
  });

  // 3) Pausa com o mouse em cima (curto de 4 s); sai depois que o mouse sai
  await pagina.evaluate(() => {
    document.querySelectorAll('.ms-aviso').forEach(e => e.remove());
    MsAvisos.toast('Pausa', 'info', 1500);
  });
  await pagina.hover('.ms-aviso');
  await pagina.waitForTimeout(2200);
  const comMouse = await pagina.locator('.ms-aviso:not(.is-saindo)').count();
  await pagina.mouse.move(5, 5);
  await pagina.waitForTimeout(2200);
  saida.pausa = { comMouse, depois: await pagina.locator('.ms-aviso').count() };

  // 4) Erro de campo: marcado, mensagem ligada por aria-describedby, limpa ao digitar
  saida.campo = await pagina.evaluate(() => {
    MsAvisos.erroCampo('cpf', 'CPF inválido.');
    const c = document.getElementById('cpf');
    const fb = document.getElementById(c.getAttribute('aria-describedby'));
    const antes = { invalido: c.classList.contains('is-invalid'), texto: fb && fb.textContent, foco: document.activeElement === c };
    c.value = '1';
    c.dispatchEvent(new Event('input'));
    return { antes, depois: c.classList.contains('is-invalid') || !!document.getElementById('cpfMsErro') };
  });

  // 5) Sobrevive ao reload
  await pagina.evaluate(() => { MsAvisos.aposRecarregar('Remessa excluída.', 'sucesso'); location.reload(); });
  await pagina.waitForLoadState('load');
  await pagina.waitForTimeout(200);
  saida.reload = await pagina.evaluate(() => [...document.querySelectorAll('.ms-aviso__texto')].map(e => e.textContent));

  saida.nativos = nativos;
  saida.erros = erros;
  console.log(JSON.stringify(saida));
  await navegador.close();
})().catch(e => { console.error(e); process.exit(1); });
