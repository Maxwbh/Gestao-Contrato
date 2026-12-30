"""
P2 — painéis com permissão mista.

Quem edita na imobiliária Alfa e só lê na Beta vê os itens da Beta em cinza
("Somente leitura") nos painéis de gerar boletos, remessa, retorno e OFX, e um
aviso do que fica de fora. O servidor continua decidindo com a mesma regra
(gera só nas editáveis no lote geral e recusa o alvo direto).
"""
import json
import re
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse


def _contrato(imob, conta, numero, hoje):
    from contratos.models import Contrato, StatusContrato, TipoAmortizacao, TipoCorrecao
    from tests.fixtures.factories import CompradorFactory, ImovelFactory
    return Contrato.objects.create(
        imobiliaria=imob, imovel=ImovelFactory(imobiliaria=imob, disponivel=False),
        comprador=CompradorFactory(), numero_contrato=numero,
        data_contrato=hoje - timedelta(days=20), data_primeiro_vencimento=hoje + timedelta(days=5),
        valor_total=Decimal('12000.00'), valor_entrada=Decimal('0.00'), numero_parcelas=12,
        dia_vencimento=min((hoje + timedelta(days=5)).day, 28), tipo_amortizacao=TipoAmortizacao.PRICE,
        tipo_correcao=TipoCorrecao.FIXO, status=StatusContrato.ATIVO,
        percentual_juros_mora=Decimal('1.00'), percentual_multa=Decimal('2.00'),
    )


@pytest.fixture
def mista(db):
    from core.models import AcessoUsuario
    from financeiro.models import StatusBoleto
    from tests.fixtures.factories import ContaBancariaFactory, ImobiliariaFactory, UserFactory
    hoje = date.today()
    out = {}
    user = UserFactory()
    for nome, edita in (('Alfa Mista Ficticia', True), ('Beta Mista Ficticia', False)):
        imob = ImobiliariaFactory(nome=nome)
        conta = ContaBancariaFactory(imobiliaria=imob, banco='001', principal=True, ativo=True,
                                     convenio='1234567', cobranca_registrada=True, layout_cnab='CNAB_240')
        AcessoUsuario.objects.create(usuario=user, contabilidade=imob.contabilidade, imobiliaria=imob,
                                     ativo=True, pode_editar=edita, pode_excluir=False)
        contrato = _contrato(imob, conta, f'CTR-{nome[:4].upper()}-1', hoje)
        # parcela 2: boleto já gerado e futuro → elegível para remessa
        contrato.parcelas.filter(numero_parcela=2).update(
            status_boleto=StatusBoleto.GERADO, nosso_numero=f'{imob.pk:06d}02',
            valor_boleto=Decimal('1000.00'), conta_bancaria=conta, data_vencimento=hoje + timedelta(days=40))
        out[nome[:4].lower()] = {'imob': imob, 'conta': conta, 'contrato': contrato}
    client = Client()
    client.force_login(user)
    out.update(user=user, client=client, hoje=hoje)
    return out


def _html(resp):
    assert resp.status_code == 200
    return resp.content.decode()


def _botao(html, classe, atributo, valor):
    """Tag de abertura do botão com a classe e o data-atributo indicados."""
    for m in re.finditer(r'<button[^>]*>', html, re.S):
        tag = m.group(0)
        if classe in tag and f'{atributo}="{valor}"' in tag:
            return tag
    raise AssertionError(f'botão {classe} {atributo}={valor} não encontrado')


class TestRemessaPainel:
    def test_conta_so_leitura_em_cinza_e_aviso(self, mista):
        html = _html(mista['client'].get(reverse('financeiro:remessa_painel')))
        alfa = _botao(html, 'btn-gerar-conta', 'data-conta', mista['alfa']['conta'].pk)
        beta = _botao(html, 'btn-gerar-conta', 'data-conta', mista['beta']['conta'].pk)
        assert 'data-somente-leitura' not in alfa
        assert 'aria-disabled="true"' in beta and 'data-somente-leitura' in beta
        assert 'fora-da-edicao' in html and 'Beta Mista Ficticia' in html
        assert 'Fica de fora da remessa: 1 boleto' in html

    def test_gerar_todos_conta_so_as_editaveis(self, mista):
        html = _html(mista['client'].get(reverse('financeiro:remessa_painel')))
        todos = re.search(r'<button[^>]*id="btnGerarTodos"[^>]*>(.*?)</button>', html, re.S)
        assert 'data-somente-leitura' not in todos.group(0)
        assert 'Gerar 1 arquivo (1 boleto)' in ' '.join(todos.group(1).split())

    def test_filtro_so_leitura_deixa_gerar_todos_em_cinza(self, mista):
        url = reverse('financeiro:remessa_painel') + f'?imobiliaria={mista["beta"]["imob"].pk}'
        html = _html(mista['client'].get(url))
        tag = re.search(r'<button[^>]*id="btnGerarTodos"[^>]*>', html, re.S).group(0)
        assert 'aria-disabled="true"' in tag and 'data-somente-leitura' in tag

    def test_servidor_continua_recusando_conta_so_leitura(self, mista):
        resp = mista['client'].post(reverse('financeiro:remessa_painel_gerar'),
                                    data=json.dumps({'escopo': 'conta',
                                                     'conta_bancaria_id': mista['beta']['conta'].pk}),
                                    content_type='application/json')
        assert resp.status_code == 403


def _url_boletos(mista, **extra):
    venc = mista['alfa']['contrato'].parcelas.get(numero_parcela=1).data_vencimento
    q = f'?mes={venc.month}&ano={venc.year}'
    for k, v in extra.items():
        q += f'&{k}={v}'
    return reverse('financeiro:boletos_painel') + q


class TestBoletosPainel:
    def test_grupo_so_leitura_em_cinza_e_aviso(self, mista):
        html = _html(mista['client'].get(_url_boletos(mista)))
        alfa = _botao(html, 'btn-gerar-imob', 'data-imob', mista['alfa']['imob'].pk)
        beta = _botao(html, 'btn-gerar-imob', 'data-imob', mista['beta']['imob'].pk)
        assert 'data-somente-leitura' not in alfa
        assert 'data-somente-leitura' in beta
        ctr_beta = _botao(html, 'btn-gerar-contrato', 'data-contrato', mista['beta']['contrato'].pk)
        assert 'data-somente-leitura' in ctr_beta
        assert 'Fica' in html and 'de fora da geração' in html
        # Lote geral ainda permitido (há imobiliária editável)
        abrir = re.search(r'<button[^>]*id="btnAbrirModal"[^>]*>', html, re.S).group(0)
        assert 'data-somente-leitura' not in abrir

    def test_so_leitura_no_filtro_deixa_lote_em_cinza(self, mista):
        url = _url_boletos(mista, imobiliaria=mista['beta']['imob'].pk)
        html = _html(mista['client'].get(url))
        abrir = re.search(r'<button[^>]*id="btnAbrirModal"[^>]*>', html, re.S).group(0)
        assert 'data-somente-leitura' in abrir


class TestRetornoPainel:
    def test_conta_so_leitura_em_cinza(self, mista):
        from financeiro.models import StatusArquivoRemessa
        from tests.fixtures.factories import ArquivoRemessaFactory
        for k in ('alfa', 'beta'):
            ArquivoRemessaFactory(conta_bancaria=mista[k]['conta'], status=StatusArquivoRemessa.ENVIADO)
        html = _html(mista['client'].get(reverse('financeiro:retorno_painel')))
        alfa = _botao(html, 'btn-upload-retorno', 'data-conta', mista['alfa']['conta'].pk)
        beta = _botao(html, 'btn-upload-retorno', 'data-conta', mista['beta']['conta'].pk)
        assert 'data-somente-leitura' not in alfa
        assert 'data-somente-leitura' in beta
        assert 'Fica de fora da importação: 1 conta' in html


class TestOFX:
    def test_opcao_so_leitura_marcada(self, mista):
        html = _html(mista['client'].get(reverse('financeiro:upload_ofx')))
        beta = mista['beta']['imob']
        assert re.search(rf'<option value="{beta.pk}" data-so-leitura="1">', html)
        assert re.search(rf'<option value="{mista["alfa"]["imob"].pk}">', html)
        assert 'id="ofxSoLeitura"' in html


class TestSuperusuario:
    def test_sem_cinza_nem_aviso(self, mista):
        from tests.fixtures.factories import SuperUserFactory
        c = Client()
        c.force_login(SuperUserFactory())
        html = _html(c.get(reverse('financeiro:remessa_painel')))
        assert 'fora-da-edicao' not in html
        assert 'data-somente-leitura' not in _botao(html, 'btn-gerar-conta', 'data-conta',
                                                     mista['beta']['conta'].pk)
