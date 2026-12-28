"""UX35 — componente global de ajuda contextual (ⓘ)."""
from pathlib import Path

from django import forms
from django.conf import settings
from django.template import Context, Template
from django.template.loader import render_to_string

RAIZ = Path(settings.BASE_DIR)


class _FormExemplo(forms.Form):
    convenio = forms.CharField(label='Convênio', help_text='Código do convênio no banco.')
    nome = forms.CharField(label='Nome')


def test_help_text_do_crispy_marcado_para_virar_ajuda():
    html = Template('{% load crispy_forms_tags %}{{ form|crispy }}').render(
        Context({'form': _FormExemplo()}))
    # o texto e o id (aria-describedby) continuam no HTML: sem JS fica visível
    assert 'id="id_convenio_helptext" class="form-text" data-ajuda' in html
    assert 'Código do convênio no banco.' in html
    assert 'aria-describedby="id_convenio_helptext"' in html
    # campo sem help_text não ganha nada
    assert 'id_nome_helptext' not in html


def test_include_manual_renderiza_botao_acessivel():
    html = render_to_string('components/ajuda.html', {
        'rotulo': 'Sequencial de remessa', 'texto': 'Número da próxima remessa.', 'id': 'aj-seq'})
    assert 'type="button"' in html
    assert 'aria-label="Ajuda: Sequencial de remessa"' in html
    assert 'aria-expanded="false"' in html
    assert 'role="tooltip" id="aj-seq"' in html
    assert 'Número da próxima remessa.' in html
    assert 'data-ajuda-componente' in html


def test_include_manual_escapa_texto():
    html = render_to_string('components/ajuda.html', {'rotulo': 'X', 'texto': '<b>oi</b>'})
    assert '<b>oi</b>' not in html
    assert '&lt;b&gt;oi&lt;/b&gt;' in html


def test_base_carrega_script_e_estilos():
    base = (RAIZ / 'templates/base.html').read_text(encoding='utf-8')
    assert "js/ajuda-contextual.js" in base
    css = (RAIZ / 'static/css/custom.css').read_text(encoding='utf-8')
    for regra in ('.ajuda-btn', '.ajuda-pop', 'max-width: 300px', 'font-size: 13px',
                  'html:not(.ajuda-js) .ajuda-pop'):
        assert regra in css
    js = (RAIZ / 'static/js/ajuda-contextual.js').read_text(encoding='utf-8')
    for trecho in ("'Escape'", 'focusout', 'mouseenter', 'aria-expanded', 'data-ajuda-fixa'):
        assert trecho in js
