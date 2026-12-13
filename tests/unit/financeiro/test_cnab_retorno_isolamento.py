"""
Retorno CNAB — isolamento por conta bancária e registros repetidos.

- O nosso número do retorno só casa com boletos da conta do arquivo (e, por
  consequência, da imobiliária dela); boleto de outra conta nunca é baixado
  nem rejeitado, e a comparação é exata após normalização (sem `endswith`).
- Dois registros do mesmo nosso número no mesmo arquivo (ex.: entrada
  confirmada seguida de liquidação) são processados um a um.
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.core.files.base import ContentFile

from financeiro.models import (
    ArquivoRetorno, ItemRetorno, StatusArquivoRetorno, StatusBoleto,
)
from financeiro.services.cnab_service import CNABService
from tests.fixtures.factories import (
    ContaBancariaFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
)


def _boleto(conta, nosso_numero, numero=1, **extra):
    """Parcela de um contrato da imobiliária da conta, com boleto gerado nela."""
    imovel = ImovelFactory(imobiliaria=conta.imobiliaria)
    contrato = ContratoFactory(imovel=imovel, imobiliaria=conta.imobiliaria)
    parcela = contrato.parcelas.get(numero_parcela=numero)
    campos = dict(
        status_boleto=StatusBoleto.GERADO,
        nosso_numero=nosso_numero,
        valor_boleto=parcela.valor_atual,
        conta_bancaria=conta,
    )
    campos.update(extra)
    type(parcela).objects.filter(pk=parcela.pk).update(**campos)
    parcela.refresh_from_db()
    return parcela


def _arquivo(conta, nome='CB0101.RET'):
    arq = ArquivoRetorno.objects.create(
        conta_bancaria=conta, nome_arquivo=nome, status=StatusArquivoRetorno.PENDENTE,
    )
    arq.arquivo.save(nome, ContentFile(('0' + ' ' * 399).encode('latin-1')), save=True)
    return arq


def _resposta(*registros):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {'retornos': [
        {
            'nosso_numero': nn,
            'codigo_ocorrencia': cod,
            'valor_titulo': str(valor),
            'valor_pago': str(valor) if cod == '06' else '0.00',
            'data_ocorrencia': '2025-05-02',
            'data_credito': '2025-05-02',
        }
        for nn, cod, valor in registros
    ]}
    return resp


def _processar(arq, *registros):
    with patch('financeiro.services.cnab_service.requests.post', return_value=_resposta(*registros)):
        return CNABService().processar_retorno(arq)


@pytest.fixture
def contas(db):
    conta_a = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob A'), banco='001')
    conta_b = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob B'), banco='001')
    return conta_a, conta_b


@pytest.mark.django_db
class TestRetornoRestritoAConta:

    def test_liquidacao_nao_quita_boleto_de_outra_imobiliaria(self, contas):
        conta_a, conta_b = contas
        parcela_a = _boleto(conta_a, '000077')
        arq_b = _arquivo(conta_b)

        res = _processar(arq_b, ('000077', '06', parcela_a.valor_atual))

        assert res['sucesso'] is True
        parcela_a.refresh_from_db()
        assert parcela_a.pago is False
        assert parcela_a.status_boleto == StatusBoleto.GERADO
        item = ItemRetorno.objects.get(arquivo_retorno=arq_b)
        assert item.parcela is None
        assert item.processado is False
        assert item.erro_processamento == 'Parcela não encontrada'

    def test_rejeicao_nao_toca_boleto_de_outra_imobiliaria(self, contas):
        conta_a, conta_b = contas
        parcela_a = _boleto(conta_a, '000078')
        arq_b = _arquivo(conta_b)

        _processar(arq_b, ('000078', '03', parcela_a.valor_atual))

        parcela_a.refresh_from_db()
        assert parcela_a.status_boleto == StatusBoleto.GERADO
        assert ItemRetorno.objects.get(arquivo_retorno=arq_b).parcela is None

    def test_nosso_numero_curto_nao_casa_por_sufixo(self, contas):
        """O nosso número 15 não pode baixar o boleto 115 (antigo `endswith`)."""
        conta_a, _ = contas
        parcela_115 = _boleto(conta_a, '115')
        arq = _arquivo(conta_a)

        _processar(arq, ('0000000015', '06', parcela_115.valor_atual))

        parcela_115.refresh_from_db()
        assert parcela_115.pago is False
        assert ItemRetorno.objects.get(arquivo_retorno=arq).parcela is None

    def test_zeros_a_esquerda_casam_na_mesma_conta(self, contas):
        conta_a, conta_b = contas
        parcela_b = _boleto(conta_b, '15')   # mesmo número, outra conta
        parcela_a = _boleto(conta_a, '15')
        arq = _arquivo(conta_a)

        _processar(arq, ('00000000000015', '06', parcela_a.valor_atual))

        parcela_a.refresh_from_db()
        parcela_b.refresh_from_db()
        assert parcela_a.pago is True
        assert parcela_b.pago is False

    def test_nosso_numero_com_dv_casa_com_o_formatado(self, contas):
        """Bradesco grava "06/00000000023-1"; o retorno traz o sequencial com DV."""
        conta_a, _ = contas
        parcela = _boleto(
            conta_a, '06/00000000023-1',
            nosso_numero_formatado='06/00000000023-1', nosso_numero_dv='1',
        )
        arq = _arquivo(conta_a)

        _processar(arq, ('000000000231', '06', parcela.valor_atual))

        parcela.refresh_from_db()
        assert parcela.pago is True


@pytest.mark.django_db
class TestRegistrosRepetidosNoMesmoArquivo:

    def test_entrada_seguida_de_liquidacao_termina_liquidado(self, contas):
        conta_a, _ = contas
        parcela = _boleto(conta_a, '000090')
        arq = _arquivo(conta_a)

        res = _processar(
            arq,
            ('000090', '02', parcela.valor_atual),
            ('000090', '06', parcela.valor_atual),
        )

        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.status_boleto == StatusBoleto.PAGO
        assert ItemRetorno.objects.filter(arquivo_retorno=arq).count() == 2
        assert res['registros_processados'] == 2
        assert res['valor_total_pago'] == parcela.valor_atual

    def test_reprocessar_nao_duplica_itens(self, contas):
        conta_a, _ = contas
        parcela = _boleto(conta_a, '000091')
        arq = _arquivo(conta_a)
        registros = (
            ('000091', '02', parcela.valor_atual),
            ('000091', '06', parcela.valor_atual),
        )
        _processar(arq, *registros)
        res = _processar(arq, *registros)

        assert ItemRetorno.objects.filter(arquivo_retorno=arq).count() == 2
        assert res['registros_processados'] == 2
        parcela.refresh_from_db()
        assert parcela.pago is True
        assert parcela.historico_pagamentos.count() == 1
