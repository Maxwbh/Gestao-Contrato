"""
Padrão de interface §2 — confirmação (static/js/ms-confirmar.js).

- Os testes estáticos impedem a volta do confirm() do navegador e das cópias
  locais do modal de exclusão, e garantem que toda tela que usa o componente o carrega.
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
COMPONENTE = 'js/ms-confirmar.js'
CONFIRM_NATIVO = re.compile(r'(?<![\w.])(?:window\.)?confirm\(')


def _telas():
    yield from TEMPLATES.rglob('*.html')
    for arq in (RAIZ / 'static' / 'js').glob('*.js'):
        if arq.name != 'ms-confirmar.js':  # o único fallback, para navegador sem <dialog>
            yield arq


def test_sem_confirm_do_navegador():
    achados = []
    for arq in _telas():
        for n, linha in enumerate(arq.read_text(encoding='utf-8').splitlines(), 1):
            if linha.lstrip().startswith('//'):
                continue
            if CONFIRM_NATIVO.search(linha):
                achados.append(f'{arq.relative_to(RAIZ)}:{n}')
    assert not achados, (
        'Use MsConfirmar.perguntar() ou data-confirmar '
        '(docs/development/PADRAO_INTERFACE.md §2): ' + ', '.join(achados)
    )


def test_sem_copias_do_modal_de_exclusao():
    achados = [str(a.relative_to(RAIZ)) for a in TEMPLATES.rglob('*.html')
               if 'id="modalExclusao"' in a.read_text(encoding='utf-8')]
    assert not achados, f'Use MsConfirmar.excluir(): {achados}'


def test_sem_modais_de_confirmacao_proprios():
    """Cancelar contrato, excluir minuta e cancelar boleto usam o MsConfirmar
    (migrados em 30/12/2026); os modais próprios não voltam."""
    marcas = ('id="modalCancelamento"', 'id="modalExcluir{{', 'id="modalCancelar"')
    achados = [f'{a.relative_to(RAIZ)}: {m}' for a in TEMPLATES.rglob('*.html')
               for m in marcas if m in a.read_text(encoding='utf-8')]
    assert not achados, f'Use MsConfirmar: {achados}'


def test_telas_avulsas_carregam_os_tokens():
    """Tela que não herda o base.html e usa os componentes precisa das cores da
    marca: sem ms-tokens.css o diálogo e os avisos ficam sem fundo."""
    faltando = [str(a.relative_to(RAIZ)) for a in TEMPLATES.rglob('*.html')
                if 'componentes.css' in (t := a.read_text(encoding='utf-8'))
                and '{% extends' not in t and 'ms-tokens.css' not in t]
    assert not faltando, f'Inclua css/ms-tokens.css: {faltando}'


def _carrega(arq, vistos=()):
    texto = arq.read_text(encoding='utf-8')
    if COMPONENTE in texto:
        return True
    m = re.search(r"{%\s*extends\s+['\"]([^'\"]+)['\"]", texto)
    if not m or m.group(1) in vistos:
        return False
    pai = TEMPLATES / m.group(1)
    return pai.exists() and _carrega(pai, vistos + (m.group(1),))


def _incluido_por_quem_carrega(arq):
    """Parciais ({% include %}) valem se algum template que as inclui carrega o componente."""
    nome = str(arq.relative_to(TEMPLATES))
    quem_inclui = [o for o in TEMPLATES.rglob('*.html')
                   if f"'{nome}'" in o.read_text(encoding='utf-8') or f'"{nome}"' in o.read_text(encoding='utf-8')]
    if not quem_inclui and '/partials/' in f'/{nome}':
        return True  # parcial que nenhuma tela inclui não chega ao navegador
    return any(_carrega(o) for o in quem_inclui)


def test_telas_que_confirmam_carregam_o_componente():
    faltando = []
    for arq in TEMPLATES.rglob('*.html'):
        texto = arq.read_text(encoding='utf-8')
        if 'MsConfirmar' not in texto and 'data-confirmar' not in texto and 'confirmarExclusao(' not in texto:
            continue
        if not (_carrega(arq) or _incluido_por_quem_carrega(arq)):
            faltando.append(str(arq.relative_to(RAIZ)))
    assert not faltando, f'Telas sem {COMPONENTE}: {faltando}'


def test_botoes_vermelhos_sem_confirm_generico():
    """O custom.js perguntava "Tem certeza…?" em todo botão vermelho de envio,
    que já fica numa tela ou modal de confirmação: a pessoa confirmava duas vezes."""
    custom = (RAIZ / 'static' / 'js' / 'custom.js').read_text(encoding='utf-8')
    assert 'Tem certeza que deseja executar esta ação' not in custom


def _node_com_playwright():
    node = shutil.which('node')
    if not node:
        return None
    r = subprocess.run([node, '-e', "require('playwright')"], capture_output=True)
    return node if r.returncode == 0 else None


@pytest.mark.slow
def test_navegador_dialogo_de_confirmacao():
    node = _node_com_playwright()
    if not node:
        pytest.skip('Node com Playwright indisponível')
    script = RAIZ / 'tests' / 'unit' / 'js' / 'ms_confirmar_e2e.js'
    r = subprocess.run([node, str(script), str(RAIZ)], capture_output=True, text=True, timeout=90)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip('Chromium do Playwright indisponível')
    assert r.returncode == 0, r.stderr
    saida = json.loads(r.stdout.strip().splitlines()[-1])

    assert saida['aberto'] == {
        'titulo': 'Excluir contrato FIC-0001?', 'mensagem': 'Não dá para desfazer.',
        'botao': 'Excluir contrato', 'vermelho': True, 'foco': 'Cancelar', 'rotulado': True,
    }
    assert saida['esc'] == {'aberto': False, 'posts': 0}
    assert saida['funcao'] == {
        'foco': 'Gerar 3 boletos', 'resumo': 'TotalR$ 30,00', 'cancelar': False, 'confirmar': True,
    }
    assert saida['campo'] == {
        'visivel': True, 'rotulo': 'Motivo (opcional)', 'sim': True, 'valor': 'Pago por fora', 'escondido': True,
    }
    assert saida['envio'] == {'posts': 1, 'corpo': 'x=1&acao=excluir'}
    assert saida['link'] == {'posts': 1, 'corpo': 'csrfmiddlewaretoken=tok-ficticio'}
    assert saida['erros'] == []


@pytest.mark.django_db
def test_cancelar_contrato_no_detalhe(client, django_user_model):
    """Sem parcela paga: pergunta (MsConfirmar) e envia o formulário escondido.
    Com parcela paga: só o aviso, sem pergunta nem envio (regra do servidor)."""
    from django.urls import reverse
    from core.hashids_utils import encode_id
    from tests.fixtures.factories import ContratoFactory
    contrato = ContratoFactory(numero_contrato='CTR-CONF-0001')
    client.force_login(django_user_model.objects.create_superuser(username='admin-conf-ficticio', password='x'))
    from django.utils.html import escapejs
    titulo = f"titulo: 'Cancelar o contrato {escapejs('CTR-CONF-0001')}?'"
    url = reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)})
    html = client.get(url).content.decode()
    assert titulo in html
    assert 'id="formCancelarContrato"' in html and reverse('contratos:excluir', kwargs={'hid': encode_id(contrato.pk)}) in html
    parcela = contrato.parcelas.order_by('numero_parcela').first()
    parcela.pago = True
    parcela.save()
    html = client.get(url).content.decode()
    assert 'tem 1 parcela(s) paga(s) e não pode ser cancelado' in html
    assert titulo not in html
