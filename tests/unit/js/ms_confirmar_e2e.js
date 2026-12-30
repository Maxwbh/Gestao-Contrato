// Padrão de interface §2 — teste de navegador do static/js/ms-confirmar.js.
// Uso: node ms_confirmar_e2e.js <raiz-do-projeto>. Imprime um JSON com as medições;
// as asserções ficam em tests/unit/test_confirmar.py.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const raiz = process.argv[2];

const PAGINA = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/static/css/movimento.css">
<link rel="stylesheet" href="/static/css/componentes.css"></head><body>
<input type="hidden" name="csrfmiddlewaretoken" value="tok-ficticio">
<form id="fExcluir" method="post" action="/enviar" data-confirmar="Não dá para desfazer."
      data-confirmar-titulo="Excluir contrato FIC-0001?" data-confirmar-botao="Excluir contrato" data-confirmar-destrutivo>
  <input name="x" value="1"><button id="bExcluir" type="submit" name="acao" value="excluir">Excluir</button></form>
<a id="lPost" href="/enviar" data-confirmar="Some do portal." data-confirmar-titulo="Revogar?" data-confirmar-metodo="post">Revogar</a>
<script src="/static/js/ms-confirmar.js"></script>
<script src="/static/js/ms-processamento.js"></script>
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
      return rota.fulfill({ contentType: 'text/html; charset=utf-8', body: '<p id="ok">ok</p>' });
    }
    return rota.fulfill({ status: 404, body: '' });
  });
  await pagina.goto('http://teste.local/teste');
  const saida = {};

  // 1) Formulário destrutivo: abre o diálogo, foco em Cancelar, Esc cancela sem enviar
  await pagina.click('#bExcluir');
  await pagina.waitForSelector('dialog.ms-confirmar[open]');
  saida.aberto = await pagina.evaluate(() => {
    const d = document.querySelector('dialog.ms-confirmar');
    return {
      titulo: d.querySelector('.ms-confirmar__titulo').textContent,
      mensagem: d.querySelector('.ms-confirmar__mensagem').textContent,
      botao: d.querySelector('.ms-confirmar__confirmar').textContent,
      vermelho: d.querySelector('.ms-confirmar__confirmar').classList.contains('btn-danger'),
      foco: document.activeElement.textContent,
      rotulado: !!document.getElementById(d.getAttribute('aria-labelledby')),
    };
  });
  await pagina.keyboard.press('Escape');
  await pagina.waitForTimeout(200);
  saida.esc = { aberto: await pagina.evaluate(() => document.querySelector('dialog.ms-confirmar').open), posts };

  // 2) Função: Cancelar devolve false; Confirmar devolve true
  saida.funcao = await pagina.evaluate(async () => {
    const d = document.querySelector('dialog.ms-confirmar');
    const p1 = MsConfirmar.perguntar({ titulo: 'Gerar 3 boletos?', confirmar: 'Gerar 3 boletos', resumo: [['Total', 'R$ 30,00']] });
    const foco = document.activeElement.textContent;
    const resumo = d.querySelector('.ms-confirmar__resumo').textContent;
    d.querySelector('.ms-confirmar__cancelar').click();
    const r1 = await p1;
    const p2 = MsConfirmar.perguntar({ titulo: 'Gerar 3 boletos?', confirmar: 'Gerar 3 boletos' });
    d.querySelector('.ms-confirmar__confirmar').click();
    return { foco, resumo, cancelar: r1, confirmar: await p2 };
  });

  // 2b) Campo opcional (motivo): aparece, devolve o texto no sim e some sem `campo`
  saida.campo = await pagina.evaluate(async () => {
    const d = document.querySelector('dialog.ms-confirmar');
    const opcoes = { titulo: 'Cancelar este boleto?', confirmar: 'Cancelar boleto', destrutivo: true, campo: { rotulo: 'Motivo (opcional)' } };
    const p = MsConfirmar.perguntar(opcoes);
    const caixa = d.querySelector('.ms-confirmar__campo');
    const visivel = !caixa.hidden, rotulo = caixa.textContent.trim();
    caixa.querySelector('textarea').value = '  Pago por fora  ';
    d.querySelector('.ms-confirmar__confirmar').click();
    const sim = await p;
    const p2 = MsConfirmar.perguntar({ titulo: 'Outra?' });
    const escondido = d.querySelector('.ms-confirmar__campo').hidden;
    d.querySelector('.ms-confirmar__cancelar').click(); await p2;
    return { visivel, rotulo, sim, valor: opcoes.campo.valor, escondido };
  });

  // 3) Formulário: no sim, um único envio, com o valor do botão
  await pagina.click('#bExcluir');
  await pagina.waitForSelector('dialog.ms-confirmar[open]');
  await pagina.click('.ms-confirmar__confirmar');
  await pagina.waitForSelector('#ok', { timeout: 5000 });
  saida.envio = { posts, corpo };

  // 4) Link com data-confirmar-metodo="post": vira POST com o token CSRF
  await pagina.goto('http://teste.local/teste');
  posts = 0;
  await pagina.click('#lPost');
  await pagina.waitForSelector('dialog.ms-confirmar[open]');
  await pagina.click('.ms-confirmar__confirmar');
  await pagina.waitForSelector('#ok', { timeout: 5000 });
  saida.link = { posts, corpo };
  saida.erros = erros;
  console.log(JSON.stringify(saida));
  await navegador.close();
})().catch(e => { console.error(e); process.exit(1); });
