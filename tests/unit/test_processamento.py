"""
Padrão de interface §1 — botões de processamento (static/js/ms-processamento.js).

- Os testes estáticos impedem a volta do padrão manual (desabilitar o botão e
  pintar um spinner à mão) e garantem que toda tela que usa o componente o carrega.
- O teste de navegador roda o JS real no Chromium: clique repetido gera uma
  única requisição. Ele é pulado quando o ambiente não tem Node com Playwright.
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
COMPONENTE = 'js/ms-processamento.js'
BASES = ('base.html', 'portal_comprador/portal_base.html')

# O mesmo elemento: desabilitado e com spinner pintado à mão, a até 3 linhas.
PADRAO_MANUAL = re.compile(
    r"\b([\w.]+)\.disabled\s*=\s*true;?[^\n]*\n?(?:[^\n]*\n){0,2}?[^\n]*"
    r"\b\1\.innerHTML\s*=\s*['\"`][^\n]*(?:fa-spinner|spinner-border)"
)


def _telas():
    yield from TEMPLATES.rglob('*.html')
    yield from (RAIZ / 'static' / 'js').glob('*.js')


def test_sem_padrao_manual_de_spinner():
    achados = []
    for arq in _telas():
        texto = arq.read_text(encoding='utf-8')
        for m in PADRAO_MANUAL.finditer(texto):
            linha = texto[:m.start()].count('\n') + 1
            achados.append(f'{arq.relative_to(RAIZ)}:{linha}')
    assert not achados, (
        'Use MsProcessamento.iniciar/concluir ou data-processando '
        '(docs/development/PADRAO_INTERFACE.md §1): ' + ', '.join(achados)
    )


def _carrega_componente(arq, vistos=()):
    texto = arq.read_text(encoding='utf-8')
    if COMPONENTE in texto:
        return True
    m = re.search(r"{%\s*extends\s+['\"]([^'\"]+)['\"]", texto)
    if not m or m.group(1) in vistos:
        return False
    pai = TEMPLATES / m.group(1)
    return pai.exists() and _carrega_componente(pai, vistos + (m.group(1),))


@pytest.mark.parametrize('base', BASES)
def test_bases_carregam_componente_e_estilos(base):
    texto = (TEMPLATES / base).read_text(encoding='utf-8')
    assert COMPONENTE in texto
    assert 'css/componentes.css' in texto


def test_telas_que_usam_o_componente_o_carregam():
    faltando = []
    for arq in TEMPLATES.rglob('*.html'):
        texto = arq.read_text(encoding='utf-8')
        if 'MsProcessamento' not in texto and 'data-processando' not in texto:
            continue
        if not _carrega_componente(arq):
            faltando.append(str(arq.relative_to(RAIZ)))
    assert not faltando, f'Telas sem {COMPONENTE}: {faltando}'


def test_handler_antigo_de_submit_removido():
    """O handler do custom.js desabilitava o 1º botão até em forms GET e com
    preventDefault, e não voltava ao usar o "Voltar" do navegador."""
    custom = (RAIZ / 'static' / 'js' / 'custom.js').read_text(encoding='utf-8')
    assert "querySelector('button[type=\"submit\"]')" not in custom


def _node_com_playwright():
    node = shutil.which('node')
    if not node:
        return None
    r = subprocess.run([node, '-e', "require('playwright')"], capture_output=True)
    return node if r.returncode == 0 else None


@pytest.mark.slow
def test_navegador_clique_repetido_gera_uma_requisicao():
    node = _node_com_playwright()
    if not node:
        pytest.skip('Node com Playwright indisponível')
    script = RAIZ / 'tests' / 'unit' / 'js' / 'ms_processamento_e2e.js'
    r = subprocess.run([node, str(script), str(RAIZ)], capture_output=True, text=True, timeout=90)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip('Chromium do Playwright indisponível')
    assert r.returncode == 0, r.stderr
    saida = json.loads(r.stdout.strip().splitlines()[-1])

    ex = saida['executar']
    assert ex['chamadas'] == 1
    assert ex['segundoIgnorado'] is True
    assert ex['durante'] == {
        'ariaBusy': 'true', 'desabilitado': True, 'texto': 'Gerando boletos…', 'larguraFixa': True,
    }
    assert ex['concluido'] == 'Pronto'
    assert ex['final'] == 'Gerar boletos'
    assert ex['ariaBusyFinal'] is None and ex['desabilitadoFinal'] is False

    assert saida['erro'] == {'texto': 'Gerar boletos', 'tremor': True, 'desabilitado': False}
    assert saida['naoTocados'] == {'fetch': None, 'get': None}

    fp = saida['formPost']
    assert fp['posts'] == 1
    assert fp['corpo'] == 'x=1&acao=salvar'  # o botão segue habilitado para ir no POST
    assert fp['ariaBusy'] == 'true' and fp['texto'] == 'Salvando…'
    assert saida['erros'] == []


def test_modal_de_erro_so_mostra_copiar_no_erro_nao_tratado():
    """Padrão de interface §3: mensagem já tratada pelo sistema mostra só o OK;
    "Copiar" é para o erro não tratado (opcoes.tecnico)."""
    base = (TEMPLATES / 'base.html').read_text(encoding='utf-8')
    botao = re.search(r'<button[^>]*id="errorModalCopiar"[^>]*>', base, re.S)
    assert botao, 'botão Copiar do modal de erro não encontrado'
    assert 'display: none' in botao.group(0)
    assert botao.group(0).count('style=') == 1
    assert "copiar.style.display = opcoes.tecnico ? '' : 'none';" in base
