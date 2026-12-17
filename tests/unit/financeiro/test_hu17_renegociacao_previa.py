"""
HU-17 — renegociação com prévia (Revisão de UX, entrega 1).

- Antes de gravar, a prévia mostra os juros e multas dispensados em R$ e
  compara antes × depois (total, vencimentos, parcelas, boletos afetados).
- Prévia e cancelamento não alteram o contrato.
- A confirmação só grava o que o operador viu na prévia.
- Bug 41: a data de hoje era aceita no formulário e recusada pelo servidor,
  que perdia o que foi preenchido. Agora o formulário usa o mesmo limite
  (amanhã) e, com erro, volta com o que foi preenchido, sem gravar nada.
"""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from financeiro.models import Parcela, StatusBoleto
from tests.fixtures.factories import ContratoFactory, ParcelaFactory, SuperUserFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente():
    c = Client()
    c.force_login(SuperUserFactory())
    return c


@pytest.fixture
def contrato():
    # juros 1% a.m. e multa 2% (padrão da factory)
    return ContratoFactory()


def _vencida(contrato, dias=30, valor='1000.00', **kw):
    return ParcelaFactory(contrato=contrato, valor_original=Decimal(valor),
                          valor_atual=Decimal(valor),
                          data_vencimento=timezone.localdate() - timedelta(days=dias), **kw)


def _url(contrato):
    return reverse('financeiro:renegociar_parcelas', args=[contrato.pk])


def _snapshot(contrato):
    return list(Parcela.objects.filter(contrato=contrato).order_by('pk').values(
        'pk', 'data_vencimento', 'valor_atual', 'valor_juros', 'valor_multa'))


class TestPrevia:

    def test_previa_mostra_dispensa_e_antes_depois_sem_gravar(self, cliente, contrato):
        p1 = _vencida(contrato, dias=30, status_boleto=StatusBoleto.GERADO, nosso_numero='123')
        p2 = _vencida(contrato, dias=15, valor='500.00')
        nova =(timezone.localdate() + timedelta(days=10)).isoformat()
        antes = _snapshot(contrato)

        resp = cliente.post(_url(contrato), {
            'acao': 'previa', 'parcela_ids': [p1.pk, p2.pk],
            f'nova_data_{p1.pk}': nova, f'novo_valor_{p1.pk}': '950,00',
            f'novo_valor_{p2.pk}': '480.00',
        })

        assert resp.status_code == 200
        assert resp.context['previa'] is True
        resumo = resp.context['resumo']
        # p1: 30 dias → juros R$ 10,00 + multa R$ 20,00; p2: 15 dias → R$ 2,50 + R$ 10,00
        assert resumo['juros'] == Decimal('12.50')
        assert resumo['multa'] == Decimal('30.00')
        assert resumo['dispensado'] == Decimal('42.50')
        assert resumo['total_antes'] == Decimal('1542.50')
        assert resumo['total_depois'] == Decimal('1430.00')
        assert resumo['qtd'] == 2
        assert resumo['em_atraso_antes'] == 2
        assert resumo['em_atraso_depois'] == 1        # p2 mantém o vencimento
        assert [ln['parcela'].pk for ln in resumo['boletos_afetados']] == [p1.pk]
        assert [ln['parcela'].pk for ln in resumo['mantem_vencimento']] == [p2.pk]
        linha_p1 = resumo['alteradas'][0]
        assert linha_p1['venc_depois'].isoformat() == nova
        assert linha_p1['valor_depois'] == Decimal('950.00')
        html = resp.content.decode()
        assert 'R$ 42,50' in html
        assert 'Renegociar 2 parcela(s) e dispensar R$ 42,50' in html
        # nada gravado
        assert _snapshot(contrato) == antes

    def test_dispensa_usa_encargos_de_hoje_e_nao_os_campos_gravados(self, cliente, contrato):
        p = _vencida(contrato, dias=30, valor_juros=Decimal('0.00'), valor_multa=Decimal('0.00'))
        nova = (timezone.localdate() + timedelta(days=5)).isoformat()

        resp = cliente.post(_url(contrato), {
            'acao': 'previa', 'parcela_ids': [p.pk], f'nova_data_{p.pk}': nova})

        juros, multa = p.calcular_juros_multa(timezone.localdate())
        assert resp.context['resumo']['dispensado'] == (juros + multa).quantize(Decimal('0.01'))
        assert resp.context['resumo']['dispensado'] == Decimal('30.00')

    def test_voltar_e_ajustar_preserva_o_preenchido(self, cliente, contrato):
        p = _vencida(contrato)
        nova = (timezone.localdate() + timedelta(days=5)).isoformat()

        resp = cliente.post(_url(contrato), {
            'acao': 'editar', 'parcela_ids': [p.pk], f'nova_data_{p.pk}': nova,
            f'novo_valor_{p.pk}': '900,00'})

        assert resp.status_code == 200
        assert not resp.context.get('previa')
        linha = resp.context['linhas'][0]
        assert linha['selecionada'] and linha['nova_data_str'] == nova
        assert linha['novo_valor_str'] == '900,00'


class TestConfirmacao:

    def _previa(self, cliente, contrato, dados):
        return cliente.post(_url(contrato), {'acao': 'previa', **dados}).context['resumo']

    def test_confirmar_grava_o_que_a_previa_mostrou(self, cliente, contrato):
        p = _vencida(contrato, dias=30)
        nova = timezone.localdate() + timedelta(days=10)
        dados = {'parcela_ids': [p.pk], f'nova_data_{p.pk}': nova.isoformat(),
                 f'novo_valor_{p.pk}': '950,00'}
        resumo = self._previa(cliente, contrato, dados)

        resp = cliente.post(_url(contrato), {
            'acao': 'confirmar', 'assinatura_previa': resumo['assinatura'], **dados})

        assert resp.status_code == 302
        p.refresh_from_db()
        assert p.data_vencimento == nova
        assert p.valor_atual == Decimal('950.00')
        assert p.valor_juros == Decimal('0.00') and p.valor_multa == Decimal('0.00')
        assert p.valor_total == resumo['total_depois']

    def test_confirmar_sem_previa_mostra_a_previa_e_nao_grava(self, cliente, contrato):
        p = _vencida(contrato)
        antes = _snapshot(contrato)

        resp = cliente.post(_url(contrato), {
            'acao': 'confirmar', 'parcela_ids': [p.pk],
            f'nova_data_{p.pk}': (timezone.localdate() + timedelta(days=3)).isoformat()})

        assert resp.status_code == 200
        assert resp.context['previa'] is True
        assert resp.context['previa_mudou'] is False
        assert _snapshot(contrato) == antes

    def test_confirmar_com_valores_diferentes_da_previa_nao_grava(self, cliente, contrato):
        p = _vencida(contrato)
        dados = {'parcela_ids': [p.pk],
                 f'nova_data_{p.pk}': (timezone.localdate() + timedelta(days=3)).isoformat()}
        resumo = self._previa(cliente, contrato, dados)
        # outro operador altera a parcela entre a prévia e a confirmação
        Parcela.objects.filter(pk=p.pk).update(valor_atual=Decimal('1200.00'))
        antes = _snapshot(contrato)

        resp = cliente.post(_url(contrato), {
            'acao': 'confirmar', 'assinatura_previa': resumo['assinatura'], **dados})

        assert resp.status_code == 200
        assert resp.context['previa_mudou'] is True
        assert _snapshot(contrato) == antes

    def test_cancelar_e_um_link_que_nao_grava(self, cliente, contrato):
        p = _vencida(contrato)
        resp = cliente.post(_url(contrato), {
            'acao': 'previa', 'parcela_ids': [p.pk],
            f'nova_data_{p.pk}': (timezone.localdate() + timedelta(days=3)).isoformat()})
        antes = _snapshot(contrato)

        html = resp.content.decode()
        assert 'Cancelar sem alterar' in html
        assert cliente.get(reverse('contratos:detalhe', args=[encode_id(contrato.pk)])).status_code == 200
        assert _snapshot(contrato) == antes


class TestBug41DataDeHoje:

    def test_formulario_usa_amanha_como_data_minima(self, cliente, contrato):
        _vencida(contrato)
        amanha = (timezone.localdate() + timedelta(days=1)).isoformat()

        resp = cliente.get(_url(contrato))

        html = resp.content.decode()
        assert f'min="{amanha}"' in html
        assert f'min="{timezone.localdate().isoformat()}"' not in html

    def test_data_de_hoje_volta_ao_formulario_com_o_preenchido_e_nao_grava(self, cliente, contrato):
        p1 = _vencida(contrato)
        p2 = _vencida(contrato, dias=10)
        hoje = timezone.localdate().isoformat()
        futura = (timezone.localdate() + timedelta(days=7)).isoformat()
        antes = _snapshot(contrato)

        resp = cliente.post(_url(contrato), {
            'acao': 'previa', 'parcela_ids': [p1.pk, p2.pk],
            f'nova_data_{p1.pk}': hoje, f'novo_valor_{p1.pk}': '800,00',
            f'nova_data_{p2.pk}': futura,
        })

        assert resp.status_code == 200          # antes: redirecionava e perdia tudo
        assert not resp.context.get('previa')
        assert any('posterior a hoje' in e for e in resp.context['erros'])
        linhas = {ln['parcela'].pk: ln for ln in resp.context['linhas']}
        assert linhas[p1.pk]['nova_data_str'] == hoje
        assert linhas[p1.pk]['novo_valor_str'] == '800,00'
        assert linhas[p2.pk]['nova_data_str'] == futura and linhas[p2.pk]['selecionada']
        html = resp.content.decode()
        assert f'value="{hoje}"' in html and 'value="800,00"' in html
        # nada gravado, nem a parcela válida (sem gravação parcial)
        assert _snapshot(contrato) == antes
