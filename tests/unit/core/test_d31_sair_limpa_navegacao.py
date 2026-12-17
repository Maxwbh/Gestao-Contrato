"""
D31 (revisão 2) — a limpeza de favoritos e recentes ao sair funciona com o
"Sair" como link, como formulário (POST) ou botão com `formaction`, e também
pelo marcador que a view de saída grava para a página seguinte (login).

A regra do navegador fica em `static/js/sair-limpa-navegacao.js` e é
exercitada aqui com o Node (pulado se o Node não estiver instalado), com um
documento mínimo simulado.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from tests.fixtures.factories import UserFactory

ARQUIVO_JS = Path(settings.BASE_DIR) / 'static' / 'js' / 'sair-limpa-navegacao.js'
BASE = 'https://gc.exemplo/financeiro/parcelas/'

SCRIPT_NODE = r"""
const m = require(process.argv[1]);
const BASE = process.argv[2];

function armazenamento(chaves) {
  const dados = new Map(chaves.map(k => [k, '[]']));
  return {
    get length() { return dados.size; },
    key(i) { return Array.from(dados.keys())[i] ?? null; },
    removeItem(k) { dados.delete(k); },
    chaves() { return Array.from(dados.keys()).sort(); },
  };
}
function elemento(tag, attrs, pai) {
  return { tagName: tag, parentNode: pai || null,
           getAttribute(n) { return (attrs && n in attrs) ? attrs[n] : null; } };
}
function documento(cookie) {
  const ouvintes = {};
  return {
    cookie: cookie || '',
    addEventListener(tipo, fn, captura) { (ouvintes[tipo] = ouvintes[tipo] || []).push([fn, captura]); },
    disparar(tipo, ev) { (ouvintes[tipo] || []).forEach(([fn]) => fn(ev)); },
    ouvintes,
  };
}
const CHAVES = ['gc_nav_fav_7', 'gc_nav_rec_7', 'gc_nav_fav_9', 'outra_coisa'];
const SAIDA = '/accounts/logout/';

function cenario(nome, tipo, montarEvento, cookie) {
  const st = armazenamento(CHAVES);
  const doc = documento(cookie);
  const marcado = m.instalarLimpezaNaSaida(doc, st, SAIDA, BASE);
  if (tipo) doc.disparar(tipo, montarEvento());
  return { nome, restantes: st.chaves(), marcado, cookie: doc.cookie,
           captura: Object.values(doc.ouvintes).every(l => l.every(([, c]) => c === true)) };
}

const linkSair = elemento('A', { href: SAIDA });
const iconeNoLink = elemento('I', {}, linkSair);
const formSair = elemento('FORM', { action: SAIDA, method: 'post' });
const botaoNoForm = elemento('BUTTON', { type: 'submit' }, formSair);
const formOutro = elemento('FORM', { action: '/financeiro/parcelas/' });
const botaoFormaction = elemento('BUTTON', { formaction: 'https://gc.exemplo/accounts/logout/' }, formOutro);
const linkOutro = elemento('A', { href: '/contratos/' });
const formSemAcao = elemento('FORM', {});

console.log(JSON.stringify([
  cenario('link', 'click', () => ({ target: linkSair })),
  cenario('ícone dentro do link', 'click', () => ({ target: iconeNoLink })),
  cenario('formulário POST', 'submit', () => ({ target: formSair, submitter: botaoNoForm })),
  cenario('botão com formaction', 'submit', () => ({ target: formOutro, submitter: botaoFormaction })),
  cenario('outro link', 'click', () => ({ target: linkOutro })),
  cenario('outro formulário', 'submit', () => ({ target: formOutro, submitter: null })),
  cenario('formulário sem action (página atual)', 'submit', () => ({ target: formSemAcao })),
  cenario('marcador do servidor', null, null, 'csrftoken=x; gc_saiu=1'),
  cenario('sem marcador', null, null, 'csrftoken=x'),
]));
"""

SO_OUTRA = ['outra_coisa']
TODAS = sorted(['gc_nav_fav_7', 'gc_nav_rec_7', 'gc_nav_fav_9', 'outra_coisa'])


@pytest.mark.skipif(shutil.which('node') is None, reason='Node não instalado')
def test_limpeza_independe_do_elemento_de_saida():
    r = subprocess.run(['node', '-e', SCRIPT_NODE, str(ARQUIVO_JS), BASE],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    res = {c['nome']: c for c in json.loads(r.stdout)}
    for nome in ('link', 'ícone dentro do link', 'formulário POST', 'botão com formaction',
                 'marcador do servidor'):
        assert res[nome]['restantes'] == SO_OUTRA, nome
    for nome in ('outro link', 'outro formulário', 'formulário sem action (página atual)',
                 'sem marcador'):
        assert res[nome]['restantes'] == TODAS, nome
    assert res['marcador do servidor']['marcado'] is True
    assert 'gc_saiu=; Max-Age=0' in res['marcador do servidor']['cookie']
    assert res['sem marcador']['marcado'] is False
    # ouvintes no documento em captura: valem para link ou formulário criados depois
    assert all(c['captura'] for c in res.values())


@pytest.mark.django_db
class TestSaidaNoServidor:
    @pytest.mark.parametrize('metodo', ['get', 'post'])
    def test_saida_por_link_ou_formulario_grava_marcador(self, client, metodo):
        client.force_login(UserFactory())
        resp = getattr(client, metodo)(reverse('accounts:logout'))
        assert resp.status_code == 302
        assert resp.url == reverse('accounts:login')
        marcador = resp.cookies['gc_saiu']
        assert marcador.value == '1'
        assert int(marcador['max-age']) == 300
        assert '_auth_user_id' not in client.session

    def test_login_e_paginas_internas_carregam_a_limpeza(self, client):
        html_login = client.get(reverse('accounts:login')).content.decode()
        assert 'js/sair-limpa-navegacao.js' in html_login
        assert "instalarLimpezaNaSaida(document" in html_login
        client.force_login(UserFactory())
        html = client.get(reverse('core:dashboard')).content.decode()
        assert 'js/sair-limpa-navegacao.js' in html
        assert "'/accounts/logout/'" in html
