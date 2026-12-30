"""
Somente leitura — duas barreiras (decisão de 30/12/2026).

1. Visual: quem só tem leitura vê os botões de editar e excluir em cinza e
   desativados (aria-disabled + data-somente-leitura com o motivo). O botão não
   some, porque sumir parece erro ou falta.
2. Execução: o servidor recusa a mesma ação, mesmo que alguém contorne a tela,
   e nada muda no banco.

Os dois lados usam a mesma regra (AcessoUsuario.pode_editar / pode_excluir),
por isso cada caso confere as duas barreiras. Dados fictícios.
"""
import json
import re

import pytest
from django.template import Context, Template
from django.test import RequestFactory
from django.urls import reverse

from core.hashids_utils import encode_id
from core.models import AcessoUsuario, Comprador, Imobiliaria, Imovel

pytestmark = pytest.mark.django_db

MARCA_EDITAR = 'data-somente-leitura="Somente leitura: seu acesso a esta imobiliária não permite editar."'
MARCA_EXCLUIR = 'data-somente-leitura="Somente leitura: seu acesso a esta imobiliária não permite excluir."'


@pytest.fixture
def cenario(django_user_model):
    from tests.fixtures.factories import ImobiliariaFactory, ImovelFactory, ContratoFactory
    minha = ImobiliariaFactory(nome='Imobiliária Leitura Fictícia')
    imovel = ImovelFactory(imobiliaria=minha, identificacao='Lote Leitura 01')
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=minha), numero_contrato='CTR-SL-0001')
    u = django_user_model.objects.create_user(username='usuario-leitura-ficticio', password='x')
    acesso = AcessoUsuario.objects.create(usuario=u, contabilidade=minha.contabilidade, imobiliaria=minha,
                                          pode_editar=False, pode_excluir=False, ativo=True)
    return {'user': u, 'acesso': acesso, 'minha': minha, 'imovel': imovel,
            'contrato': contrato, 'comprador': contrato.comprador}


def _logar(client, c, editar=False, excluir=False):
    c['acesso'].pode_editar = editar
    c['acesso'].pode_excluir = excluir
    c['acesso'].save()
    client.force_login(c['user'])


def _botao(html, trecho):
    """A tag de abertura do elemento que contém `trecho`."""
    i = html.index(trecho)
    ini = max(html.rfind('<a ', 0, i), html.rfind('<button', 0, i))
    return html[ini:html.index('>', i) + 1]


# =============================================================================
# A regra da tela (template tag)
# =============================================================================

class TestTag:
    def _render(self, user, obj, acao):
        req = RequestFactory().get('/')
        req.user = user
        tpl = Template("{% load permissoes_tags %}<a{% somente_leitura obj acao %}></a>|{% permite obj acao %}")
        return tpl.render(Context({'request': req, 'obj': obj, 'acao': acao}))

    def test_sem_permissao_gera_marca_e_false(self, cenario):
        html = self._render(cenario['user'], cenario['contrato'], 'editar')
        assert 'aria-disabled="true"' in html and MARCA_EDITAR in html
        assert html.endswith('|false')

    def test_com_permissao_nao_marca(self, cenario):
        cenario['acesso'].pode_editar = True
        cenario['acesso'].save()
        assert self._render(cenario['user'], cenario['contrato'], 'editar') == '<a></a>|true'
        # Editar não libera excluir
        assert MARCA_EXCLUIR in self._render(cenario['user'], cenario['contrato'], 'excluir')

    def test_acesso_inativo_marca(self, cenario):
        cenario['acesso'].pode_editar = True
        cenario['acesso'].ativo = False
        cenario['acesso'].save()
        assert MARCA_EDITAR in self._render(cenario['user'], cenario['imovel'], 'editar')

    def test_superusuario_nunca_marca(self, cenario, django_user_model):
        su = django_user_model.objects.create_superuser(username='admin-leitura-ficticio', password='x')
        for obj in (cenario['contrato'], cenario['imovel'], cenario['minha'], cenario['comprador']):
            assert self._render(su, obj, 'excluir') == '<a></a>|true'

    def test_objetos_pelo_contrato_e_pela_imobiliaria(self, cenario):
        parcela = cenario['contrato'].parcelas.first()
        assert MARCA_EDITAR in self._render(cenario['user'], parcela, 'editar')
        assert MARCA_EXCLUIR in self._render(cenario['user'], cenario['minha'], 'excluir')
        assert MARCA_EDITAR in self._render(cenario['user'], cenario['comprador'], 'editar')

    def test_acao_invalida(self, cenario):
        with pytest.raises(ValueError):
            self._render(cenario['user'], cenario['contrato'], 'apagar')


# =============================================================================
# Barreira 1 (tela) + barreira 2 (servidor), ação por ação
# =============================================================================

class TestContrato:
    def test_lista_marca_editar_e_cancelar(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('contratos:listar')).content.decode()
        assert 'pode_editar: false' in html and 'pode_excluir: false' in html
        assert '${MsPermissao.attrs(d.pode_editar)}' in html
        _logar(client, cenario, editar=True, excluir=True)
        html = client.get(reverse('contratos:listar')).content.decode()
        assert 'pode_editar: true' in html and 'pode_excluir: true' in html

    def test_detalhe_marca_editar_e_cancelar(self, client, cenario):
        _logar(client, cenario)
        hid = encode_id(cenario['contrato'].pk)
        html = client.get(reverse('contratos:detalhe', kwargs={'hid': hid})).content.decode()
        editar = _botao(html, f'href="{reverse("contratos:editar", kwargs={"hid": hid})}" class="btn btn-sm btn-primary"')
        assert MARCA_EDITAR in editar
        assert MARCA_EXCLUIR in _botao(html, 'onclick="confirmarCancelamento()"')

    def test_servidor_recusa_editar_e_cancelar(self, client, cenario):
        _logar(client, cenario)
        c = cenario['contrato']
        hid = encode_id(c.pk)
        r = client.post(reverse('contratos:editar', kwargs={'hid': hid}), {'numero_contrato': 'ALTERADO'})
        assert r.status_code == 403
        r = client.post(reverse('contratos:excluir', kwargs={'hid': hid}))
        assert r.status_code == 403
        c.refresh_from_db()
        assert c.numero_contrato == 'CTR-SL-0001' and c.status != 'CANCELADO'


class TestImovel:
    def test_lista_mostra_os_botoes_em_cinza(self, client, cenario):
        _logar(client, cenario)
        im = cenario['imovel']
        html = client.get(reverse('core:listar_imoveis')).content.decode()
        assert MARCA_EDITAR in _botao(html, f'href="{reverse("core:editar_imovel", kwargs={"pk": im.pk})}"')
        assert MARCA_EXCLUIR in _botao(html, f'aria-label="Excluir {im.identificacao}"')
        _logar(client, cenario, editar=True)
        html = client.get(reverse('core:listar_imoveis')).content.decode()
        assert MARCA_EDITAR not in _botao(html, f'href="{reverse("core:editar_imovel", kwargs={"pk": im.pk})}"')
        assert MARCA_EXCLUIR in _botao(html, f'aria-label="Excluir {im.identificacao}"')

    def test_mapa_manda_a_permissao(self, cenario):
        from core.views import _imovel_para_mapa
        im = cenario['imovel']
        im.latitude, im.longitude = -19.46, -44.24
        leitura = _imovel_para_mapa(im, editaveis=set())
        assert leitura['editUrl'] == reverse('core:editar_imovel', args=[im.pk])
        assert leitura['podeEditar'] is False
        assert _imovel_para_mapa(im, editaveis={im.imobiliaria_id})['podeEditar'] is True
        assert _imovel_para_mapa(im)['podeEditar'] is True

    def test_servidor_recusa_editar_e_excluir(self, client, cenario):
        _logar(client, cenario)
        im = cenario['imovel']
        client.post(reverse('core:editar_imovel', kwargs={'pk': im.pk}),
                    {'identificacao': 'Alterado', 'imobiliaria': cenario['minha'].pk})
        client.post(reverse('core:excluir_imovel', kwargs={'pk': im.pk}))
        im = Imovel.objects.get(pk=im.pk)
        assert im.identificacao == 'Lote Leitura 01' and im.ativo


class TestComprador:
    def test_lista_marca(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('core:listar_compradores')).content.decode()
        assert 'pode_editar: false' in html and 'pode_excluir: false' in html
        _logar(client, cenario, editar=True)
        html = client.get(reverse('core:listar_compradores')).content.decode()
        assert 'pode_editar: true' in html and 'pode_excluir: false' in html

    def test_servidor_recusa_excluir(self, client, cenario):
        _logar(client, cenario, editar=True)
        comp = cenario['comprador']
        client.post(reverse('core:excluir_comprador', kwargs={'pk': comp.pk}))
        assert Comprador.objects.get(pk=comp.pk).ativo


class TestImobiliaria:
    def test_lista_mostra_o_excluir_em_cinza(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('core:listar_imobiliarias')).content.decode()
        assert MARCA_EXCLUIR in _botao(html, f'aria-label="Excluir {cenario["minha"].nome}"')

    def test_servidor_recusa_excluir(self, client, cenario):
        _logar(client, cenario)
        imob = cenario['minha']
        r = client.post(reverse('core:api_imobiliaria_excluir', kwargs={'pk': imob.pk}),
                        json.dumps({}), content_type='application/json')
        assert r.status_code == 403
        assert Imobiliaria.objects.get(pk=imob.pk).ativo


class TestReajuste:
    def test_lista_e_servidor(self, client, cenario):
        from tests.fixtures.factories import ReajusteFactory
        reaj = ReajusteFactory(contrato=cenario['contrato'])
        _logar(client, cenario)
        html = client.get(reverse('financeiro:listar_reajustes')).content.decode()
        assert re.search(rf'hid: "{encode_id(reaj.pk)}",\s*pode_editar: false', html)
        indice = reaj.indice_tipo
        r = client.post(reverse('financeiro:alterar_indice_reajuste', kwargs={'hid': encode_id(reaj.pk)}),
                        {'indice_tipo': 'IGPM' if indice != 'IGPM' else 'IPCA'})
        assert r.status_code == 403
        reaj.refresh_from_db()
        assert reaj.indice_tipo == indice


# =============================================================================
# O navegador bloqueia o clique (componente)
# =============================================================================

def test_componente_carregado_e_estilizado():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[2]
    base = (raiz / 'templates/base.html').read_text()
    assert "js/ms-permissao.js" in base
    js = (raiz / 'static/js/ms-permissao.js').read_text()
    for trecho in ("addEventListener('click'", "addEventListener('keydown'", "addEventListener('submit'",
                   'stopImmediatePropagation', 'MsAvisos.toast'):
        assert trecho in js
    css = (raiz / 'static/css/componentes.css').read_text()
    assert '[data-somente-leitura]' in css and 'not-allowed' in css


# =============================================================================
# Todas as ações de gravação (decisão de 30/12/2026, extensão)
# =============================================================================

def _rotas_de_gravacao(c):
    """(rota, kwargs, dados) que o servidor recusa para quem só tem leitura."""
    contrato, parcela = c['contrato'], c['contrato'].parcelas.order_by('numero_parcela').first()
    ph, ch = encode_id(parcela.pk), encode_id(contrato.pk)
    return [
        ('financeiro:gerar_boleto', {'hid': ph}, {}),
        ('financeiro:cancelar_boleto', {'hid': ph}, {}),
        ('financeiro:boleto_email', {'hid': ph}, {}),
        ('financeiro:gerar_novo_link_publico', {'hid': ph}, {}),
        ('financeiro:notificar_inadimplente', {'hid': ph}, {}),
        ('financeiro:registrar_pagamento', {'hid': ph}, {'valor_pago': '1.00', 'data_pagamento': '2026-01-10'}),
        ('financeiro:gerar_carne', {'contrato_id': contrato.pk}, {}),
        ('financeiro:renegociar_parcelas', {'contrato_id': contrato.pk}, {'acao': 'previa'}),
        ('financeiro:simulador_antecipacao', {'contrato_id': contrato.pk}, {'action': 'aplicar'}),
        ('contratos:minutas_criar', {'hid': ch}, {'versao': 'v9', 'titulo': 'X', 'conteudo': 'X'}),
        ('contratos:intermediarias_criar', {'contrato_hid': ch}, {'mes_vencimento': 6, 'valor': '10.00'}),
        ('contratos:api_tabela_juros', {'hid': ch}, {}),
    ]


class TestTodasAsGravacoes:
    def test_servidor_recusa_cada_gravacao(self, client, cenario):
        from financeiro.models import Parcela
        _logar(client, cenario)
        parcela = cenario['contrato'].parcelas.order_by('numero_parcela').first()
        antes = Parcela.objects.filter(pk=parcela.pk).values().first()
        for rota, kw, dados in _rotas_de_gravacao(cenario):
            r = client.post(reverse(rota, kwargs=kw), dados, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            assert r.status_code == 403, (rota, r.status_code)
        assert Parcela.objects.filter(pk=parcela.pk).values().first() == antes
        assert not cenario['contrato'].minutas.exists()
        assert not cenario['contrato'].intermediarias.exists()

    def test_detalhe_do_contrato_marca_cada_gravacao(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('contratos:detalhe', kwargs={'hid': encode_id(cenario['contrato'].pk)})).content.decode()
        for gatilho in ('onclick="abrirModalCarne()"', 'onclick="salvarFaixaJuros()"',
                        'onclick="enviarBoletoEmailServidor(this)"', 'onclick="gerarNovoLinkCompartilhar(this)"',
                        'data-bs-target="#formAddJuros"', 'aria-label="Registrar Pagamento"'):
            assert MARCA_EDITAR in _botao(html, gatilho), gatilho
        renegociar = reverse('financeiro:renegociar_parcelas', kwargs={'contrato_id': cenario['contrato'].pk})
        assert MARCA_EDITAR in _botao(html, f'href="{renegociar}"')
        # Leitura continua ativa: simular antecipação
        simular = reverse('financeiro:simulador_antecipacao', kwargs={'contrato_id': cenario['contrato'].pk})
        assert 'data-somente-leitura' not in _botao(html, f'href="{simular}"')

    def test_com_edicao_nada_fica_cinza_no_detalhe(self, client, cenario):
        _logar(client, cenario, editar=True, excluir=True)
        html = client.get(reverse('contratos:detalhe', kwargs={'hid': encode_id(cenario['contrato'].pk)})).content.decode()
        assert 'data-somente-leitura="' not in html

    def test_parcela_detalhe_e_pagamento(self, client, cenario):
        _logar(client, cenario)
        ph = encode_id(cenario['contrato'].parcelas.order_by('numero_parcela').first().pk)
        html = client.get(reverse('financeiro:detalhe_parcela', kwargs={'hid': ph})).content.decode()
        pagar = reverse('financeiro:registrar_pagamento', kwargs={'hid': ph})
        assert MARCA_EDITAR in _botao(html, f'href="{pagar}" class="btn btn-success"')
        for condicional in ('id="btnGerarBoleto"', 'id="btnNotificar"'):  # dependem da situação da parcela
            if condicional in html:
                assert MARCA_EDITAR in _botao(html, condicional)
        html = client.get(reverse('financeiro:registrar_pagamento', kwargs={'hid': ph})).content.decode()
        assert MARCA_EDITAR in _botao(html, 'id="btnConfirmarPagamento"')

    def test_lista_de_parcelas_manda_a_permissao(self, client, cenario):
        _logar(client, cenario)
        html = client.get(reverse('financeiro:listar_parcelas')).content.decode()
        assert 'pode_editar: false' in html
        assert 'MsPermissao.aplicar(barra.querySelectorAll' in html
        assert html.count('data-ms-gravacao onclick=') == 3

    def test_formularios_de_edicao_marcam_a_area(self, client, cenario):
        _logar(client, cenario)
        for url in (reverse('contratos:editar', kwargs={'hid': encode_id(cenario['contrato'].pk)}),
                    reverse('core:editar_imovel', kwargs={'pk': cenario['imovel'].pk}),
                    reverse('core:editar_comprador', kwargs={'pk': cenario['comprador'].pk}),
                    reverse('contratos:minutas_criar', kwargs={'hid': encode_id(cenario['contrato'].pk)})):
            html = client.get(url).content.decode()
            assert 'data-ms-area-somente-leitura="editar"' in html, url
        html = client.get(reverse('core:excluir_imovel', kwargs={'pk': cenario['imovel'].pk})).content.decode()
        assert 'data-ms-area-somente-leitura="excluir"' in html

    def test_paineis_sem_imobiliaria_editavel(self, client, cenario):
        _logar(client, cenario)
        marca = 'data-somente-leitura="Somente leitura: seu acesso não permite gravar em nenhuma imobiliária."'
        for rota, gatilho in (('financeiro:upload_ofx', 'id="btnImportarDeVerdade"'),
                              ('financeiro:retorno_painel', 'id="btnConfirmarUpload"')):
            html = client.get(reverse(rota)).content.decode()
            assert marca in _botao(html, gatilho), rota
        _logar(client, cenario, editar=True)
        html = client.get(reverse('financeiro:upload_ofx')).content.decode()
        assert marca not in html

    def test_reajuste_em_lote_segue_a_hu06(self, client, cenario):
        """HU-06: aplicar reajuste exige só o acesso ativo — nada de cinza ali."""
        _logar(client, cenario)
        html = client.get(reverse('financeiro:reajustes_pendentes')).content.decode()
        assert r'data-somente-leitura="' not in html
