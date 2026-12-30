// Padrão de interface §1 — teste de navegador do static/js/ms-processamento.js.
// Uso: node ms_processamento_e2e.js <raiz-do-projeto>. Imprime um JSON com as medições;
// as asserções ficam em tests/unit/test_processamento.py.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const raiz = process.argv[2];

const PAGINA = `<!doctype html><html><head>
<link rel="stylesheet" href="/static/css/movimento.css">
<link rel="stylesheet" href="/static/css/componentes.css"></head><body>
<button id="bExec" type="button">Gerar boletos</button>
<form id="fPost" method="post" action="/enviar"><input name="x" value="1">
  <button id="bPost" type="submit" name="acao" value="salvar" data-processando="Salvando…">Salvar</button></form>
<form id="fFetch" method="post" action="/enviar"><button id="bFetch" type="submit">Via fetch</button></form>
<form id="fGet" method="get" action="/buscar"><button id="bGet" type="submit">Buscar</button></form>
<script src="/static/js/ms-processamento.js"></script>
<script>document.getElementById('fFetch').addEventListener('submit', e => e.preventDefault());</script>
</body></html>`;

(async () => {
  const navegador = await chromium.launch();
  const pagina = await navegador.newPage();
  const erros = [];
  pagina.on('pageerror', e => erros.push(e.message));
  let posts = 0;
  let corpo = '';
  await pagina.route('**/*', async rota => {
    const url = new URL(rota.request().url());
    if (url.pathname === '/teste') return rota.fulfill({ contentType: 'text/html; charset=utf-8', body: PAGINA });
    if (url.pathname.startsWith('/static/')) {
      return rota.fulfill({
        body: fs.readFileSync(path.join(raiz, url.pathname)),
        contentType: url.pathname.endsWith('.css') ? 'text/css; charset=utf-8' : 'text/javascript; charset=utf-8',
      });
    }
    if (url.pathname === '/enviar') {
      posts++;
      corpo = rota.request().postData();
      await new Promise(r => setTimeout(r, 600));
      return rota.fulfill({ contentType: 'text/html; charset=utf-8', body: '<p id="ok">ok</p>' });
    }
    if (url.pathname === '/buscar') {
      await new Promise(r => setTimeout(r, 800));
      return rota.fulfill({ contentType: 'text/html; charset=utf-8', body: '<p id="busca">ok</p>' });
    }
    return rota.fulfill({ status: 404, body: '' });
  });
  await pagina.goto('http://teste.local/teste');
  const saida = {};

  // 1) executar(): clique repetido não chama a operação de novo; estados durante e depois
  saida.executar = await pagina.evaluate(async () => {
    let chamadas = 0;
    const b = document.getElementById('bExec');
    const op = () => new Promise(r => { chamadas++; setTimeout(() => r(true), 200); });
    const primeiro = MsProcessamento.executar(b, op, { texto: 'Gerando boletos…' });
    const segundo = MsProcessamento.executar(b, op);
    const durante = {
      ariaBusy: b.getAttribute('aria-busy'), desabilitado: b.disabled,
      texto: b.textContent.trim(), larguraFixa: !!b.style.minWidth,
    };
    await primeiro;
    const segundoIgnorado = (await segundo) === undefined;
    const concluido = b.textContent.trim();
    await new Promise(r => setTimeout(r, 1700));
    return {
      chamadas, durante, segundoIgnorado, concluido,
      final: b.textContent.trim(), ariaBusyFinal: b.getAttribute('aria-busy'), desabilitadoFinal: b.disabled,
    };
  });

  // 2) erro: volta ao rótulo, habilitado, com o tremor
  saida.erro = await pagina.evaluate(async () => {
    const b = document.getElementById('bExec');
    await MsProcessamento.executar(b, () => Promise.resolve(false));
    return { texto: b.textContent.trim(), tremor: b.classList.contains('mov-tremor'), desabilitado: b.disabled };
  });

  // 3) formulário com preventDefault (envio por fetch) e formulário GET: não são tocados
  await pagina.click('#bFetch');
  saida.naoTocados = await pagina.evaluate(() => new Promise(r => {
    const g = document.getElementById('bGet');
    g.click();  // a navegação demora 800ms: mede antes de a página trocar
    setTimeout(() => r({
      fetch: document.getElementById('bFetch').getAttribute('aria-busy'),
      get: g.getAttribute('aria-busy'),
    }), 50);
  }));
  await pagina.waitForSelector('#busca', { timeout: 5000 });
  await pagina.goto('http://teste.local/teste');

  // 4) formulário POST: três cliques rápidos geram um único POST, com o valor do botão
  saida.formPost = await pagina.evaluate(() => new Promise(r => {
    const b = document.getElementById('bPost');
    b.click();
    setTimeout(() => b.click(), 20);
    setTimeout(() => document.getElementById('fPost').requestSubmit(b), 40);
    setTimeout(() => r({ ariaBusy: b.getAttribute('aria-busy'), texto: b.textContent.trim() }), 60);
  }));
  await pagina.waitForSelector('#ok', { timeout: 5000 });
  await pagina.waitForTimeout(800);
  saida.formPost.posts = posts;
  saida.formPost.corpo = corpo;
  saida.erros = erros;
  console.log(JSON.stringify(saida));
  await navegador.close();
})().catch(e => { console.error(e); process.exit(1); });
