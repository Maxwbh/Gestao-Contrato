"""
Padrão de interface §4 — dicas e nome acessível (static/js/ms-dicas.js).

- Botão ou link só com ícone precisa de aria-label (o leitor de tela não lê ícone).
- Sem a dica do Materialize; as bases carregam o componente.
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
BASES = (
    'base.html', 'portal_comprador/portal_base.html',
    'core/setup.html', 'financeiro/visualizar_boleto.html',
)

CONTROLE = re.compile(
    r'<(button|a)\b((?:[^>"\']|"[^"]*"|\'[^\']*\')*)>(.*?)</\1\s*>', re.S | re.I
)
ICONE = re.compile(r'<i\b[^>]*\bfa-')


def _arquivos():
    yield from TEMPLATES.rglob('*.html')
    yield from (p for p in (RAIZ / 'static' / 'js').glob('*.js') if '.min.' not in p.name)


def _so_icone(interno):
    """True: só ícone; False: tem texto; None: conteúdo montado em tempo de execução."""
    t = re.sub(r'\{%.*?%\}|\{#.*?#\}', '', interno, flags=re.S)
    if '{{' in t or re.search(r"'\s*\+|\+\s*'|\$\{", t):
        return None
    t = re.sub(
        r'<(i|span)\b[^>]*\b(visually-hidden|sr-only)\b[^>]*>.*?</\1>', 'X', t, flags=re.S
    )
    t = re.sub(r'<[^>]+>|&nbsp;|&#\d+;', '', t)
    return not t.strip()


def test_botao_so_com_icone_tem_aria_label():
    achados = []
    for arq in _arquivos():
        texto = arq.read_text(encoding='utf-8')
        for m in CONTROLE.finditer(texto):
            attrs, interno = m.group(2), m.group(3)
            if not ICONE.search(interno) or _so_icone(interno) is not True:
                continue
            if re.search(r'\baria-label(ledby)?\s*=', attrs):
                continue
            linha = texto.count('\n', 0, m.start()) + 1
            achados.append(f'{arq.relative_to(RAIZ)}:{linha}')
    assert not achados, (
        'Botão/link só com ícone sem aria-label (docs/development/PADRAO_INTERFACE.md §4): '
        + ', '.join(achados)
    )


def test_sem_dica_do_materialize():
    achados = [
        str(a.relative_to(RAIZ)) for a in _arquivos()
        if re.search(r'tooltipped|M\.Tooltip', a.read_text(encoding='utf-8'))
    ]
    assert not achados, f'Dica do Materialize: {achados}'


def test_texto_de_ajuda_nao_fica_so_na_dica():
    """O help_text dos campos continua visível (dica nunca é o único lugar de uma informação)."""
    assert 'hint_id_' not in (TEMPLATES / 'base.html').read_text(encoding='utf-8')


@pytest.mark.parametrize('base', BASES)
def test_bases_carregam_dicas(base):
    assert 'js/ms-dicas.js' in (TEMPLATES / base).read_text(encoding='utf-8')


def _node_com_playwright():
    node = shutil.which('node')
    if not node:
        return None
    r = subprocess.run([node, '-e', "require('playwright')"], capture_output=True)
    return node if r.returncode == 0 else None


@pytest.mark.slow
def test_navegador_dicas():
    node = _node_com_playwright()
    if not node:
        pytest.skip('Node com Playwright indisponível')
    script = RAIZ / 'tests' / 'unit' / 'js' / 'ms_dicas_e2e.js'
    r = subprocess.run([node, str(script), str(RAIZ)], capture_output=True, text=True, timeout=90)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip('Chromium do Playwright indisponível')
    assert r.returncode == 0, r.stderr
    saida = json.loads(r.stdout.strip().splitlines()[-1])

    assert saida['mouse'] == {
        'cedo': None, 'depois': 'Excluir parcela', 'title': None,
        'nome': 'Excluir parcela', 'role': 'tooltip',
    }
    assert saida['descricao'] == {'texto': 'Gera os boletos do mês', 'nome': None, 'descrita': 'msDica'}
    assert saida['saiu'] == {'texto': None, 'descrita': None}
    assert saida['teclado'] == {'texto': 'Editar contrato', 'aposEsc': None}
    assert saida['troca'] == {'texto': 'Remover dos favoritos', 'nome': 'Remover dos favoritos'}
    assert saida['dinamico'] == 'Copiar link'
    assert saida['erros'] == []
