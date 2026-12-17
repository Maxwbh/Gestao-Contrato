"""
D29 (HU-27) — busca: botão no celular; no computador, Ctrl+K (Cmd+K) e "/"
abrem/focam a busca, sem disparar com o foco num campo de texto.

A regra de teclado fica em `static/js/busca-atalhos.js` e é exercitada aqui
com o Node (o teste é pulado se o Node não estiver instalado).
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from tests.fixtures.factories import UserFactory

ARQUIVO_JS = Path(settings.BASE_DIR) / 'static' / 'js' / 'busca-atalhos.js'

# (descrição, evento, busca aberta?, alvo, ação esperada)
CASOS = [
    ('Ctrl+K na página', {'key': 'k', 'ctrlKey': True}, False, 'corpo', 'abrir'),
    ('Cmd+K na página', {'key': 'k', 'metaKey': True}, False, 'corpo', 'abrir'),
    ('Ctrl+K com Caps Lock', {'key': 'K', 'ctrlKey': True}, False, 'corpo', 'abrir'),
    ('/ na página', {'key': '/'}, False, 'corpo', 'abrir'),
    ('/ via AltGr (Ctrl+Alt)', {'key': '/', 'ctrlKey': True, 'altKey': True}, False, 'corpo', 'abrir'),
    ('/ com foco num botão', {'key': '/'}, False, 'botao', 'abrir'),
    ('/ com foco num checkbox', {'key': '/'}, False, 'checkbox', 'abrir'),
    ('Ctrl+K com a busca aberta foca o campo', {'key': 'k', 'ctrlKey': True}, True, 'botao', 'focar'),
    ('/ com a busca aberta foca o campo', {'key': '/'}, True, 'corpo', 'focar'),
    ('Ctrl+K no campo da busca fecha', {'key': 'k', 'ctrlKey': True}, True, 'campoBusca', 'fechar'),
    ('/ no campo da busca é texto', {'key': '/'}, True, 'campoBusca', None),
    ('/ com foco que ficou no campo da busca fechada', {'key': '/'}, False, 'campoBusca', 'abrir'),
    ('/ num campo de texto', {'key': '/'}, False, 'texto', None),
    ('Ctrl+K num campo de texto', {'key': 'k', 'ctrlKey': True}, False, 'texto', None),
    ('Cmd+K num campo de busca da tela', {'key': 'k', 'metaKey': True}, False, 'search', None),
    ('/ num textarea', {'key': '/'}, False, 'textarea', None),
    ('Ctrl+K num select', {'key': 'k', 'ctrlKey': True}, False, 'select', None),
    ('/ numa área editável', {'key': '/'}, False, 'editavel', None),
    ('Ctrl+/ não é atalho', {'key': '/', 'ctrlKey': True}, False, 'corpo', None),
    ('Cmd+/ não é atalho', {'key': '/', 'metaKey': True}, False, 'corpo', None),
    ('Ctrl+Shift+K não é atalho', {'key': 'K', 'ctrlKey': True, 'shiftKey': True}, False, 'corpo', None),
    ('K sem modificador', {'key': 'k'}, False, 'corpo', None),
    ('composição de texto (IME)', {'key': '/', 'isComposing': True}, False, 'corpo', None),
    ('evento já tratado', {'key': '/', 'defaultPrevented': True}, False, 'corpo', None),
]

SCRIPT_NODE = r"""
const m = require(process.argv[1]);
const casos = JSON.parse(process.argv[2]);
const el = (tag, extra) => Object.assign({ tagName: tag, isContentEditable: false,
  getAttribute(n) { return (extra && extra[n]) || null; } }, extra && extra.props);
const alvos = {
  corpo: el('BODY'), botao: el('BUTTON'), checkbox: el('INPUT', { type: 'checkbox' }),
  texto: el('INPUT'), search: el('INPUT', { type: 'search' }), textarea: el('TEXTAREA'),
  select: el('SELECT'), editavel: el('DIV', { props: { isContentEditable: true } }),
  campoBusca: el('INPUT', { type: 'search' }),
};
const saida = casos.map(([desc, ev, aberta, alvo]) =>
  m.acaoAtalhoBusca(Object.assign({ target: alvos[alvo] }, ev), aberta, alvos.campoBusca));
console.log(JSON.stringify(saida));
"""


@pytest.mark.skipif(shutil.which('node') is None, reason='Node não instalado')
def test_regras_dos_atalhos():
    entrada = [[d, ev, aberta, alvo] for d, ev, aberta, alvo, _ in CASOS]
    r = subprocess.run(['node', '-e', SCRIPT_NODE, str(ARQUIVO_JS), json.dumps(entrada)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    obtido = json.loads(r.stdout)
    for (desc, *_ , esperado), valor in zip(CASOS, obtido):
        assert valor == esperado, desc


@pytest.mark.django_db
class TestBuscaNaPagina:
    def test_botao_de_busca_no_celular_e_atalhos(self, client):
        client.force_login(UserFactory())
        html = client.get(reverse('core:dashboard')).content.decode()
        # botão na barra superior, visível só em telas menores (hide-on-large-only)
        assert 'class="right hide-on-large-only"' in html
        assert 'class="js-abrir-busca nav-busca-mobile"' in html
        assert 'aria-label="Buscar tela, contrato, comprador ou parcela"' in html
        # a regra dos atalhos é carregada e usada pelo teclado
        assert 'js/busca-atalhos' in html
        assert 'window.gcAcaoAtalhoBusca(e,' in html
        assert '<kbd>Ctrl</kbd>+<kbd>K</kbd> ou <kbd>/</kbd>' in html

    def test_anonimo_nao_tem_busca(self, client):
        html = client.get(reverse('accounts:login')).content.decode()
        assert 'nav-busca-mobile' not in html
