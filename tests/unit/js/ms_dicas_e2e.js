// Padrão de interface §4 — teste de navegador do static/js/ms-dicas.js.
// Uso: node ms_dicas_e2e.js <raiz-do-projeto>. Imprime um JSON com as medições;
// as asserções ficam em tests/unit/test_dicas.py.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const raiz = process.argv[2];

const PAGINA = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/css/movimento.css">
<link rel="stylesheet" href="/static/css/componentes.css"></head><body style="padding:80px">
<button id="lixo" title="Excluir parcela"><i class="fas fa-trash"></i></button>
<button id="rotulado" title="Gera os boletos do mês">Gerar</button>
<a id="so-nome" href="#" aria-label="Editar contrato"><i class="fas fa-edit"></i></a>
<button id="fav" title="Adicionar aos favoritos"><i class="fas fa-star"></i></button>
<script src="/static/js/ms-dicas.js"></script>
</body></html>`;

(async () => {
  const navegador = await chromium.launch();
  const pagina = await navegador.newPage();
  const erros = [];
  pagina.on('pageerror', e => erros.push(e.message));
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
  const visivel = () => pagina.evaluate(() => {
    const d = document.getElementById('msDica');
    return d && !d.hidden ? d.textContent : null;
  });
  const saida = {};

  // 1) Mouse: nada antes de ~300 ms, depois a dica; title saiu e virou nome
  await pagina.hover('#lixo');
  await pagina.waitForTimeout(120);
  const cedo = await visivel();
  await pagina.waitForTimeout(350);
  saida.mouse = {
    cedo,
    depois: await visivel(),
    title: await pagina.getAttribute('#lixo', 'title'),
    nome: await pagina.getAttribute('#lixo', 'aria-label'),
    role: await pagina.getAttribute('#msDica', 'role'),
  };

  // 2) Botão com texto: dica é descrição (aria-describedby), nome continua o texto
  await pagina.hover('#rotulado');
  await pagina.waitForTimeout(450);
  saida.descricao = {
    texto: await visivel(),
    nome: await pagina.getAttribute('#rotulado', 'aria-label'),
    descrita: await pagina.getAttribute('#rotulado', 'aria-describedby'),
  };
  await pagina.mouse.move(1, 1);
  await pagina.waitForTimeout(100);
  saida.saiu = { texto: await visivel(), descrita: await pagina.getAttribute('#rotulado', 'aria-describedby') };

  // 3) Teclado: Tab até o link só com ícone mostra o aria-label; Esc fecha
  await pagina.focus('#rotulado');
  await pagina.keyboard.press('Tab');
  await pagina.waitForTimeout(450);
  const teclado = await visivel();
  await pagina.keyboard.press('Escape');
  saida.teclado = { texto: teclado, aposEsc: await visivel() };

  // 4) O JS da tela troca o title: a dica e o nome acompanham
  await pagina.hover('#fav');
  await pagina.waitForTimeout(450);
  await pagina.evaluate(() => { document.getElementById('fav').title = 'Remover dos favoritos'; });
  await pagina.mouse.move(1, 1);
  await pagina.hover('#fav');
  await pagina.waitForTimeout(450);
  saida.troca = { texto: await visivel(), nome: await pagina.getAttribute('#fav', 'aria-label') };

  // 5) Elemento criado depois do carregamento também ganha dica
  await pagina.evaluate(() => {
    const b = document.createElement('button');
    b.id = 'novo'; b.title = 'Copiar link'; b.innerHTML = '<i class="fas fa-copy"></i>';
    document.body.appendChild(b);
  });
  await pagina.hover('#novo');
  await pagina.waitForTimeout(450);
  saida.dinamico = await visivel();

  saida.erros = erros;
  console.log(JSON.stringify(saida));
  await navegador.close();
})().catch(e => { console.error(e); process.exit(1); });
