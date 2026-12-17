"""
HU-13 — link público do boleto (/b/<token>/), revisão de UX (entrega 4).

- Boleto pagável: beneficiário, valor, vencimento e situação antes das opções
  de pagamento, nesta ordem: Pix, linha digitável e PDF.
- Boleto ainda não emitido: o motivo aparece em texto claro, sem opções de
  pagamento e com o contato da imobiliária.
- D33: parcela paga, boleto cancelado, contrato cancelado e link fora do prazo
  invalidam o link — a mesma página do link inexistente, sem dados.
- Link substituído: o anterior deixa de mostrar o boleto; o novo respeita as
  restrições de dados (sem CPF, e-mail ou telefone do comprador).
"""
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from contratos.models import StatusContrato
from financeiro.models import StatusBoleto
from tests.fixtures.factories import ContratoFactory

pytestmark = pytest.mark.django_db

CPF = '325.513.987-10'
EMAIL_COMPRADOR = 'comprador.privado@exemplo.com.br'
FONE_COMPRADOR = '31 98888-7777'
LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-pix-teste5204000053039865802BR6304ABCD'


@pytest.fixture(autouse=True)
def _limpa_limite_de_acessos():
    """O link público limita 20 acessos/hora por IP (cache): isola cada teste."""
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def parcela():
    contrato = ContratoFactory()
    comprador = contrato.comprador
    comprador.cpf = CPF
    comprador.email = EMAIL_COMPRADOR
    comprador.telefone = FONE_COMPRADOR
    comprador.celular = FONE_COMPRADOR
    comprador.save()
    imob = contrato.imobiliaria
    imob.telefone = '3133334444'
    imob.email = 'atendimento@imobiliaria-teste.com.br'
    imob.save()
    p = contrato.parcelas.order_by('numero_parcela').first()
    p.nosso_numero = '00001'
    p.status_boleto = StatusBoleto.GERADO
    p.linha_digitavel = LINHA
    p.pix_copia_cola = PIX
    p.boleto_pdf_db = b'%PDF-1.4 boleto'
    p.data_vencimento = timezone.localdate() + timedelta(days=10)
    p.save()
    return p


def _html(client, parcela):
    resp = client.get(parcela.get_link_publico())
    return resp, resp.content.decode()


def _sem_dados_pessoais(html):
    assert '32551398710' not in html
    assert CPF not in html
    assert EMAIL_COMPRADOR not in html
    assert FONE_COMPRADOR not in html


class TestBoletoPagavel:
    def test_ordem_resumo_e_opcoes(self, client, parcela):
        resp, html = _html(client, parcela)
        assert resp.status_code == 200
        ordem = [
            html.index('Beneficiário'),
            html.index('Valor do boleto'),
            html.index('Vencimento'),
            html.index('Situação'),
            html.index('Pix copia e cola'),
            html.index('Linha digitável'),
            html.index('Abrir boleto em PDF'),
        ]
        assert ordem == sorted(ordem)
        assert 'A vencer' in html

    def test_copia_com_confirmacao_e_alternativa_manual(self, client, parcela):
        _resp, html = _html(client, parcela)
        assert 'Copiar linha digitável' in html
        assert 'Copiar código Pix' in html
        # região que anuncia "copiado" e a instrução de cópia manual
        assert 'id="avisoCopia"' in html and 'aria-live="polite"' in html
        assert 'O código já está selecionado' in html
        # texto selecionável (textarea somente leitura) com o código completo
        assert f'readonly>{LINHA}</textarea>' in html

    def test_nao_expoe_dados_pessoais(self, client, parcela):
        _resp, html = _html(client, parcela)
        _sem_dados_pessoais(html)
        assert parcela.contrato.comprador.nome in html

    def test_contato_da_imobiliaria_clicavel(self, client, parcela):
        _resp, html = _html(client, parcela)
        assert 'href="tel:3133334444"' in html
        assert 'href="mailto:atendimento@imobiliaria-teste.com.br"' in html

    def test_vencido_mostra_total_de_hoje(self, client, parcela):
        parcela.data_vencimento = timezone.localdate() - timedelta(days=5)
        parcela.save()
        _resp, html = _html(client, parcela)
        assert 'Valor para pagamento hoje' in html
        assert 'Vencido' in html
        assert 'Copiar linha digitável' in html


class TestBoletoQueNaoDeveSerPago:
    def _sem_opcoes(self, html):
        assert 'Copiar linha digitável' not in html
        assert 'Copiar código Pix' not in html
        assert 'Abrir boleto em PDF' not in html
        assert LINHA not in html
        assert PIX not in html

    # D33: parcela paga, boleto cancelado e contrato cancelado invalidam o link
    # na hora. A página é a mesma do link inexistente: não revela a situação.

    def _link_indisponivel(self, resp, html, parcela):
        assert resp.status_code == 404
        assert 'Este link de boleto não está mais disponível' in html
        assert parcela.contrato.comprador.nome not in html
        assert 'Esta parcela já está paga' not in html
        self._sem_opcoes(html)

    def test_pago(self, client, parcela):
        parcela.pago = True
        parcela.valor_pago = parcela.valor_atual
        parcela.data_pagamento = timezone.localdate()
        parcela.status_boleto = StatusBoleto.PAGO
        parcela.save()
        resp, html = _html(client, parcela)
        self._link_indisponivel(resp, html, parcela)

    def test_pago_sem_boleto_nao_e_confundido_com_nao_emitido(self, client, parcela):
        """Parcela quitada no caixa, sem boleto: não aparece como "não emitido"."""
        parcela.pago = True
        parcela.valor_pago = parcela.valor_atual
        parcela.data_pagamento = timezone.localdate()
        parcela.nosso_numero = ''
        parcela.status_boleto = StatusBoleto.NAO_GERADO
        parcela.save()
        resp, html = _html(client, parcela)
        self._link_indisponivel(resp, html, parcela)
        assert 'ainda não foi emitido' not in html

    def test_cancelado(self, client, parcela):
        parcela.status_boleto = StatusBoleto.CANCELADO
        parcela.save()
        resp, html = _html(client, parcela)
        self._link_indisponivel(resp, html, parcela)

    def test_contrato_encerrado(self, client, parcela):
        contrato = parcela.contrato
        contrato.status = StatusContrato.CANCELADO
        contrato.save(update_fields=['status'])
        resp, html = _html(client, parcela)
        self._link_indisponivel(resp, html, parcela)
        resp = client.get(f'/b/{parcela.token_publico}/download/')
        assert resp.status_code == 404

    def test_nao_emitido(self, client, parcela):
        parcela.nosso_numero = ''
        parcela.status_boleto = StatusBoleto.NAO_GERADO
        parcela.save()
        _resp, html = _html(client, parcela)
        assert 'O boleto desta parcela ainda não foi emitido' in html
        self._sem_opcoes(html)

    @pytest.mark.parametrize('ajuste', ['pago', 'cancelado', 'nao_emitido'])
    def test_motivos_sem_dados_pessoais(self, client, parcela, ajuste):
        if ajuste == 'pago':
            parcela.pago = True
        elif ajuste == 'cancelado':
            parcela.status_boleto = StatusBoleto.CANCELADO
        else:
            parcela.nosso_numero = ''
            parcela.status_boleto = StatusBoleto.NAO_GERADO
        parcela.save()
        _resp, html = _html(client, parcela)
        _sem_dados_pessoais(html)


class TestLinkSubstituido:
    def test_renovar_token_invalida_o_anterior_e_o_novo_respeita_restricoes(self, client, parcela):
        antigo = parcela.get_link_publico()
        parcela.renovar_token()
        novo = parcela.get_link_publico()
        assert antigo != novo

        resp = client.get(antigo)
        assert resp.status_code == 404
        html = resp.content.decode()
        assert 'Este link de boleto não está mais disponível' in html
        assert LINHA not in html
        assert parcela.contrato.comprador.nome not in html
        assert parcela.contrato.imobiliaria.nome not in html
        assert client.get(antigo + 'download/').status_code == 404

        resp = client.get(novo)
        assert resp.status_code == 200
        html = resp.content.decode()
        assert LINHA in html
        _sem_dados_pessoais(html)

    def test_token_inexistente_mostra_pagina_orientativa(self, client):
        resp = client.get(f'/b/{uuid.uuid4()}/')
        assert resp.status_code == 404
        assert 'Não faça pagamentos com boletos de links antigos' in resp.content.decode()


class TestLinkExpirado:
    def test_expirado_mostra_a_mesma_pagina_do_link_invalido(self, client, parcela):
        """D33: link fora do prazo responde igual a um link inexistente."""
        parcela.data_vencimento = timezone.localdate() - timedelta(days=120)
        parcela.token_expira_em = timezone.now() - timedelta(days=1)
        parcela.save(update_fields=['data_vencimento', 'token_expira_em'])
        resp = client.get(parcela.get_link_publico())
        assert resp.status_code == 404
        html = resp.content.decode()
        assert html == client.get(f'/b/{uuid.uuid4()}/').content.decode()
        assert 'Portal do Comprador' in html
        assert 'bi bi-' not in html
        assert LINHA not in html
        assert parcela.contrato.imobiliaria.nome not in html
        _sem_dados_pessoais(html)
