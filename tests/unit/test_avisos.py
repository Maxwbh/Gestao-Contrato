"""
Padrão de interface §3 — avisos (static/js/ms-avisos.js).

- Os testes estáticos impedem a volta do alert() do navegador e de outras
  implementações de toast, e conferem que as mensagens do Django passam pelo componente.
- O teste de navegador roda o JS real no Chromium (pulado sem Node com Playwright).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from django.conf import settings

RAIZ = Path(settings.BASE_DIR)
TEMPLATES = RAIZ / 'templates'
BASES = ('base.html', 'portal_comprador/portal_base.html')
ALERT_NATIVO = re.compile(r'(?<![\w.])(?:window\.)?alert\(')


def _telas():
    yield from TEMPLATES.rglob('*.html')
    yield from (RAIZ / 'static' / 'js').glob('*.js')


def test_sem_alert_do_navegador():
    achados = []
    for arq in _telas():
        for n, linha in enumerate(arq.read_text(encoding='utf-8').splitlines(), 1):
            if linha.lstrip().startswith('//'):
                continue
            if ALERT_NATIVO.search(linha):
                achados.append(f'{arq.relative_to(RAIZ)}:{n}')
    assert not achados, (
        'Use MsAvisos.toast/erro/erroCampo (docs/development/PADRAO_INTERFACE.md §3): '
        + ', '.join(achados)
    )


def test_uma_so_implementacao_de_toast():
    """window.showToast só em ms-avisos.js; nenhuma tela monta toast próprio."""
    achados = []
    for arq in _telas():
        if arq.name == 'ms-avisos.js':
            continue
        texto = arq.read_text(encoding='utf-8')
        if re.search(r'window\.showToast\s*=', texto) or 'toast-notification' in texto \
                or 'global-toast' in texto or 'globalToastContainer' in texto:
            achados.append(str(arq.relative_to(RAIZ)))
    assert not achados, f'Toast próprio: {achados}'


@pytest.mark.parametrize('base', BASES)
def test_bases_carregam_avisos_e_mensagens(base):
    texto = (TEMPLATES / base).read_text(encoding='utf-8')
    assert 'js/ms-avisos.js' in texto
    assert "{% include 'includes/_mensagens.html' %}" in texto
    assert '{% for message in messages %}' not in texto and '{% for msg in messages %}' not in texto


def test_mensagens_do_django_sem_botao_copiar():
    """Mensagem do Django é erro já tratado: sem "Copiar" (só no erro não tratado)."""
    inc = (TEMPLATES / 'includes' / '_mensagens.html').read_text(encoding='utf-8')
    assert 'Copiar' not in inc and 'copiarMensagem' not in inc
    assert 'copiarMensagem' not in (TEMPLATES / 'base.html').read_text(encoding='utf-8')


def _node_com_playwright():
    node = shutil.which('node')
    if not node:
        return None
    r = subprocess.run([node, '-e', "require('playwright')"], capture_output=True)
    return node if r.returncode == 0 else None


@pytest.mark.slow
def test_navegador_avisos():
    node = _node_com_playwright()
    if not node:
        pytest.skip('Node com Playwright indisponível')
    script = RAIZ / 'tests' / 'unit' / 'js' / 'ms_avisos_e2e.js'
    r = subprocess.run([node, str(script), str(RAIZ)], capture_output=True, text=True, timeout=90)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip('Chromium do Playwright indisponível')
    assert r.returncode == 0, r.stderr
    saida = json.loads(r.stdout.strip().splitlines()[-1])

    dj = saida['django']
    assert dj['textos'] == ['Sucesso: Contrato salvo.', 'Atenção: Confira o índice.']
    assert 'ms-aviso--sucesso' in dj['classes'][0] and 'ms-aviso--alerta' in dj['classes'][1]
    assert dj['lista'] is False and dj['regiao'] == 'polite'

    assert saida['pilha'] == {
        'quantos': 3, 'htmlComoTexto': True, 'xss': False,
        'erroRole': 'alert', 'fecharRotulo': 'Fechar aviso',
    }
    assert saida['pausa'] == {'comMouse': 1, 'depois': 0}
    assert saida['campo'] == {'antes': {'invalido': True, 'texto': 'CPF inválido.', 'foco': True}, 'depois': False}
    # o aviso guardado vem antes das mensagens que a própria página traz
    assert saida['reload'][0] == 'Sucesso: Remessa excluída.'
    assert saida['nativos'] == [] and saida['erros'] == []
