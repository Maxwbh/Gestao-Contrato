"""
HU-07/08 — "Baixar Carnê PDF" reimprime os títulos já emitidos.

Antes, cada download chamava _montar_dados_boleto sem nosso_numero (consumia a
sequência da conta) e, em conta C6/Sicoob, registrava cobranças novas no banco
(POST /carne) a cada clique. Agora o carnê reutiliza o boleto ativo de cada
parcela, emite só as que ainda não têm, e ignora pagas/canceladas.
"""
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from financeiro.models import Parcela, StatusBoleto, StatusCobranca
from financeiro.services.boleto_service import BoletoService
from financeiro.services.carne_service import gerar_carne_pdf
from tests.fixtures.factories import (
    ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory,
)
from tests.fixtures.pdf import pdf_minimo

pytestmark = pytest.mark.django_db

CLIENT = 'financeiro.services.boleto_api_client.BoletoApiClient'


def _contrato(conta):
    return ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria))


def _com_boleto(parcela, conta, nosso_numero, status=StatusBoleto.GERADO, **kw):
    parcela.conta_bancaria = conta
    parcela.nosso_numero = nosso_numero
    parcela.status_boleto = status
    parcela.valor_boleto = parcela.valor_atual
    for k, v in kw.items():
        setattr(parcela, k, v)
    parcela.save()
    return parcela


def _resp_pdf():
    resp = MagicMock()
    resp.status_code = 200
    resp.content = pdf_minimo('CARNE')
    return resp


def _nossos_numeros_enviados(mock_post):
    arquivo = mock_post.call_args.kwargs['files']['data'][1]
    return [b['nosso_numero'] for b in json.loads(arquivo)]


class TestCarneOffline:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        imob = ImobiliariaFactory()
        self.conta = ContaBancariaFactory(imobiliaria=imob, principal=True, nosso_numero_atual=4)
        self.contrato = _contrato(self.conta)
        self.parcelas = list(self.contrato.parcelas.order_by('numero_parcela')[:3])

    def test_download_repetido_nao_consome_sequencia_e_reimprime_mesmo_titulo(self):
        for p, nn in zip(self.parcelas, ('2', '3', '4')):
            _com_boleto(p, self.conta, nn)
        esperado = [
            BoletoService()._montar_dados_boleto(p, self.conta, nosso_numero=int(nn))[0]['nosso_numero']
            for p, nn in zip(self.parcelas, ('2', '3', '4'))
        ]

        with patch('financeiro.services.boleto_service.requests.post',
                   return_value=_resp_pdf()) as mock_post, \
                patch.object(Parcela, 'gerar_boleto') as mock_emitir:
            gerar_carne_pdf(self.parcelas, self.contrato)
            gerar_carne_pdf(self.parcelas, self.contrato)

        self.conta.refresh_from_db()
        assert self.conta.nosso_numero_atual == 4
        assert not mock_emitir.called
        assert _nossos_numeros_enviados(mock_post) == esperado
        for p, nn in zip(self.parcelas, ('2', '3', '4')):
            p.refresh_from_db()
            assert p.nosso_numero == nn

    def test_so_emite_parcela_sem_boleto(self):
        p1, p2, _ = self.parcelas
        _com_boleto(p1, self.conta, '2')
        emitidas = []

        def _emitir(parcela, conta_bancaria=None, **kw):
            emitidas.append(parcela.pk)
            _com_boleto(parcela, conta_bancaria, '5')
            return {'sucesso': True}

        with patch('financeiro.services.boleto_service.requests.post',
                   return_value=_resp_pdf()) as mock_post, \
                patch.object(Parcela, 'gerar_boleto', autospec=True, side_effect=_emitir):
            gerar_carne_pdf([p1, p2], self.contrato)

        assert emitidas == [p2.pk]
        # D19: o título existente é reimpresso e validado ANTES da emissão; o
        # novo, depois dela — duas reimpressões, cada título uma vez.
        enviados = [
            len(json.loads(c.kwargs['files']['data'][1])) for c in mock_post.call_args_list
        ]
        assert enviados == [1, 1]

    def test_paga_e_cancelada_nao_entram(self):
        p1, p2, p3 = self.parcelas
        _com_boleto(p1, self.conta, '2', status=StatusBoleto.PAGO, pago=True,
                    valor_pago=p1.valor_atual)
        _com_boleto(p2, self.conta, '3', status=StatusBoleto.CANCELADO)
        _com_boleto(p3, self.conta, '4')

        with patch('financeiro.services.boleto_service.requests.post',
                   return_value=_resp_pdf()) as mock_post, \
                patch.object(Parcela, 'gerar_boleto') as mock_emitir:
            gerar_carne_pdf([p1, p2, p3], self.contrato)

        assert not mock_emitir.called
        assert len(_nossos_numeros_enviados(mock_post)) == 1

    def test_so_pagas_ou_canceladas_levanta_value_error(self):
        p1 = _com_boleto(self.parcelas[0], self.conta, '2', status=StatusBoleto.CANCELADO)
        with pytest.raises(ValueError, match='Nenhuma parcela em aberto'):
            gerar_carne_pdf([p1], self.contrato)


class TestCarneRegistrado:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        imob = ImobiliariaFactory()
        self.conta = ContaBancariaApiFactory(imobiliaria=imob, principal=True)
        self.contrato = _contrato(self.conta)
        self.parcelas = list(self.contrato.parcelas.order_by('numero_parcela')[:2])

    def _registrar(self, pdf_db=b''):
        for i, p in enumerate(self.parcelas, start=1):
            _com_boleto(p, self.conta, f'N{i}', status=StatusBoleto.REGISTRADO,
                        cobranca_id=f'K{i}', boleto_pdf_db=pdf_db or None,
                        status_cobranca=StatusCobranca.REGISTRADA, provider='sicoob')

    def test_parcela_registrada_reimprime_pdf_gravado(self):
        pdf_k1 = pdf_minimo('K1')
        self._registrar(pdf_db=pdf_k1)
        with patch(f'{CLIENT}.gerar_carne') as mock_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as mock_reg:
            resultado = gerar_carne_pdf(self.parcelas[:1], self.contrato)

        assert resultado == pdf_k1
        assert not mock_carne.called
        assert not mock_reg.called

    def test_parcelas_registradas_nao_registram_de_novo(self):
        gravado = pdf_minimo('gravado')
        self._registrar(pdf_db=gravado)
        with patch(f'{CLIENT}.gerar_carne') as mock_carne, \
                patch(f'{CLIENT}.registrar_cobranca') as mock_reg, \
                patch('financeiro.services.carne_service._concatenar_pdfs',
                      return_value=b'%PDF-junto') as mock_junta:
            resultado = gerar_carne_pdf(self.parcelas, self.contrato)

        assert resultado == b'%PDF-junto'
        assert mock_junta.call_args.args[0] == [gravado, gravado]
        assert not mock_carne.called
        assert not mock_reg.called
        for i, p in enumerate(self.parcelas, start=1):
            p.refresh_from_db()
            assert p.cobranca_id == f'K{i}'

    def test_sem_pypdf_recusa_sem_registrar_de_novo(self):
        import sys
        self._registrar(pdf_db=pdf_minimo('gravado'))
        with patch.dict(sys.modules, {'pypdf': None}), \
                patch(f'{CLIENT}.gerar_carne') as mock_carne:
            with pytest.raises(RuntimeError, match='consolidação'):
                gerar_carne_pdf(self.parcelas, self.contrato)
        assert not mock_carne.called

    def test_segundo_download_nao_registra_cobranca_duplicada(self):
        cobrancas = [
            {'cobranca_id': 'K1', 'linha_digitavel': 'L1', 'codigo_barras': 'B1',
             'nosso_numero': 'N1', 'ext_ref': 'E1', 'valor': Decimal('100.00')},
            {'cobranca_id': 'K2', 'linha_digitavel': 'L2', 'codigo_barras': 'B2',
             'nosso_numero': 'N2', 'ext_ref': 'E2', 'valor': Decimal('100.00')},
        ]
        carne = pdf_minimo('carne')
        with patch(f'{CLIENT}.gerar_carne', return_value={
                'sucesso': True, 'carne_pdf_content': carne,
                'cobrancas': cobrancas}) as mock_carne:
            assert gerar_carne_pdf(self.parcelas, self.contrato) == carne

        p1 = Parcela.objects.get(pk=self.parcelas[0].pk)
        assert p1.status_boleto == StatusBoleto.REGISTRADO
        assert p1.tem_boleto

        recarregadas = list(Parcela.objects.filter(
            pk__in=[p.pk for p in self.parcelas]).order_by('numero_parcela'))
        with patch(f'{CLIENT}.gerar_carne') as mock_carne2, \
                patch(f'{CLIENT}.consultar_cobranca',
                      return_value={'sucesso': True, 'pdf_content': pdf_minimo('banco')}) as mock_consulta, \
                patch('financeiro.services.carne_service._concatenar_pdfs',
                      return_value=b'%PDF-junto'):
            resultado = gerar_carne_pdf(recarregadas, self.contrato)

        assert mock_carne.call_count == 1
        assert not mock_carne2.called
        assert mock_consulta.call_count == 2
        assert resultado == b'%PDF-junto'
        for p in recarregadas:
            p.refresh_from_db()
        assert [p.cobranca_id for p in recarregadas] == ['K1', 'K2']
