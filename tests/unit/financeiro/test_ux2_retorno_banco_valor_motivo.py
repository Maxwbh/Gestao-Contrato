"""
Revisão de UX, entrega 2 — resposta do banco (retorno CNAB), decisões 5, 6 e 8.

- Decisão 5: arquivo cujo cabeçalho é de outro banco é recusado antes de
  processar qualquer registro; sem banco identificável, segue com aviso.
- Decisão 6: liquidação com valor pago diferente do valor do título mantém a
  baixa atual e fica sinalizada (valor do título, valor pago e diferença), com
  filtro e contador na tela do arquivo e na lista de arquivos.
- Decisão 8: o motivo é lido do campo documentado do BRCobrança
  (`motivo_ocorrencia`) e traduzido pelo mapa FEBRABAN.
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.urls import reverse

from core.hashids_utils import encode_id
from core.models import AcessoUsuario
from financeiro.models import (
    ArquivoRetorno, HistoricoPagamento, ItemRetorno, StatusArquivoRetorno, StatusBoleto,
)
from financeiro.services.cnab_service import (
    MSG_BANCO_NAO_IDENTIFICADO, CNABService, codigo_banco_do_cabecalho,
)
from financeiro.services.retorno_situacao import (
    VALOR_DIVERGENTE, anotar_contadores, contar_situacoes, divergencia_valor,
    explicar_recusa, orientar_item,
)
from tests.fixtures.factories import (
    ContaBancariaFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
)


def _header400(banco):
    """Header CNAB 400 com o código do banco nas posições 77 a 79."""
    linha = '02RETORNO01COBRANCA       ' + '0' * 20 + 'EMPRESA TESTE'.ljust(30)
    linha = linha.ljust(76) + banco + 'BANCO'.ljust(15)
    return linha.ljust(400)


def _header240(banco):
    """Header CNAB 240 com o código do banco nas posições 1 a 3."""
    return (banco + '00000' + ' ' * 9).ljust(240)


def _arquivo(conta, primeira_linha, nome='CB0101.RET'):
    arq = ArquivoRetorno.objects.create(
        conta_bancaria=conta, nome_arquivo=nome, status=StatusArquivoRetorno.PENDENTE,
    )
    conteudo = primeira_linha + '\n' + '1'.ljust(len(primeira_linha)) + '\n'
    arq.arquivo.save(nome, ContentFile(conteudo.encode('latin-1')), save=True)
    return arq


def _boleto(conta, nosso_numero, numero=1):
    imovel = ImovelFactory(imobiliaria=conta.imobiliaria)
    contrato = ContratoFactory(imovel=imovel, imobiliaria=conta.imobiliaria)
    parcela = contrato.parcelas.get(numero_parcela=numero)
    type(parcela).objects.filter(pk=parcela.pk).update(
        status_boleto=StatusBoleto.REGISTRADO, nosso_numero=nosso_numero,
        valor_boleto=parcela.valor_atual, conta_bancaria=conta,
    )
    parcela.refresh_from_db()
    return parcela


def _resposta(*registros):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {'retornos': [
        dict({'codigo_ocorrencia': '06', 'data_ocorrencia': '2025-05-02',
              'data_credito': '2025-05-02'}, **r)
        for r in registros
    ]}
    return resp


def _processar(arq, *registros):
    with patch('financeiro.services.cnab_service.requests.post',
               return_value=_resposta(*registros)) as post:
        resultado = CNABService().processar_retorno(arq)
    return resultado, post


@pytest.fixture
def conta(db):
    return ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob A'), banco='237')


@pytest.fixture
def cliente(db, conta, client):
    user = User.objects.create_user(username='contadora-ux2', password='x')
    AcessoUsuario.objects.create(
        usuario=user, imobiliaria=conta.imobiliaria,
        contabilidade=conta.imobiliaria.contabilidade,
    )
    client.force_login(user)
    return client


# ---------------------------------------------------------------------------
# Decisão 5 — banco do cabeçalho diferente do banco da conta
# ---------------------------------------------------------------------------

class TestCodigoBancoDoCabecalho:

    def test_cnab400_posicoes_77_a_79(self):
        assert codigo_banco_do_cabecalho(_header400('341'), 'CNAB_400') == '341'

    def test_cnab240_posicoes_1_a_3(self):
        assert codigo_banco_do_cabecalho(_header240('104'), 'CNAB_240') == '104'

    @pytest.mark.parametrize('linha', ['', '0' * 400, ' ' * 400, 'X' * 400])
    def test_sem_codigo_identificavel(self, linha):
        assert codigo_banco_do_cabecalho(linha, 'CNAB_400') is None


@pytest.mark.django_db
class TestBancoDivergente:

    def test_arquivo_de_outro_banco_nao_processa_nenhum_registro(self, conta):
        p = _boleto(conta, '900')
        arq = _arquivo(conta, _header400('341'))

        resultado, post = _processar(
            arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='100.00'))

        assert resultado['sucesso'] is False
        assert resultado['erro'] == (
            'Este arquivo é do banco 341 — Itaú, mas a conta selecionada é do banco '
            '237 — Bradesco. Nenhum registro foi processado.'
        )
        post.assert_not_called()
        arq.refresh_from_db()
        p.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.ERRO
        assert arq.erro_mensagem == resultado['erro']
        assert not ItemRetorno.objects.filter(arquivo_retorno=arq).exists()
        assert p.pago is False
        assert not HistoricoPagamento.objects.filter(parcela=p).exists()

    def test_cnab240_de_outro_banco_tambem_e_recusado(self, db):
        conta = ContaBancariaFactory(banco='756')
        arq = _arquivo(conta, _header240('748'))
        resultado, post = _processar(arq)
        assert resultado['sucesso'] is False
        assert 'banco 748' in resultado['erro'] and 'banco 756' in resultado['erro']
        post.assert_not_called()

    def test_mesmo_banco_processa_normalmente(self, conta):
        p = _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))
        resultado, post = _processar(
            arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='100.00'))
        assert resultado['sucesso'] is True
        assert resultado['aviso'] == ''
        post.assert_called_once()
        p.refresh_from_db()
        assert p.pago is True

    def test_santander_353_equivale_a_033(self, db):
        conta = ContaBancariaFactory(banco='033')
        arq = _arquivo(conta, _header400('353'))
        resultado, post = _processar(arq)
        assert resultado['sucesso'] is True
        post.assert_called_once()

    def test_banco_nao_identificado_segue_com_aviso(self, conta):
        p = _boleto(conta, '900')
        arq = _arquivo(conta, '0' + ' ' * 399)
        resultado, post = _processar(
            arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='100.00'))
        assert resultado['sucesso'] is True
        assert resultado['aviso'] == MSG_BANCO_NAO_IDENTIFICADO
        post.assert_called_once()
        p.refresh_from_db()
        assert p.pago is True

    def test_tela_mostra_a_mensagem_ao_processar(self, conta, cliente):
        arq = _arquivo(conta, _header400('001'))
        with patch('financeiro.services.cnab_service.requests.post') as post:
            r = cliente.post(reverse('financeiro:processar_retorno', kwargs={'hid': encode_id(arq.pk)}))
        assert r.status_code == 400
        assert 'Nenhum registro foi processado.' in r.json()['erro']
        post.assert_not_called()


# ---------------------------------------------------------------------------
# Decisão 6 — valor pago diferente do valor do título
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestValorDivergente:

    @pytest.mark.parametrize('pago, diferenca, sentido', [
        ('120.50', Decimal('20.50'), 'a mais'),
        ('90.00', Decimal('10.00'), 'a menos'),
    ])
    def test_liquidacao_com_valor_diferente_gera_alerta_e_baixa_segue_a_regra(
            self, conta, pago, diferenca, sentido):
        p = _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))

        resultado, _ = _processar(arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago=pago))

        assert resultado['sucesso'] is True
        p.refresh_from_db()
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        # Regra atual: baixa pelo valor pago, sem regra nova de pagamento parcial.
        assert item.processado is True
        assert p.pago is True
        assert p.valor_pago == Decimal(pago)
        hist = HistoricoPagamento.objects.get(item_retorno=item)
        assert hist.valor_pago == Decimal(pago)

        alerta = divergencia_valor(item)
        assert alerta['mensagem'] == 'Valor pago diferente do valor do título'
        assert alerta['valor_titulo'] == Decimal('100.00')
        assert alerta['valor_pago'] == Decimal(pago)
        assert alerta['diferenca_absoluta'] == diferenca
        assert alerta['sentido'] == sentido
        assert orientar_item(item)['alerta_valor'] == alerta
        assert contar_situacoes(arq.itens.all())[VALOR_DIVERGENTE] == 1
        # O registro continua na sua situação: pagamento recebido.
        assert orientar_item(item)['situacao'] == 'PAGAMENTO_RECEBIDO'

    def test_valor_igual_ao_centavo_nao_gera_alerta(self, conta):
        _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))
        _processar(arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='100.00'))
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert divergencia_valor(item) is None
        assert contar_situacoes(arq.itens.all())[VALOR_DIVERGENTE] == 0

    def test_um_centavo_de_diferenca_ja_gera_alerta(self, conta):
        _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))
        _processar(arq, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='100.01'))
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert divergencia_valor(item)['diferenca'] == Decimal('0.01')

    def test_recusa_nao_gera_alerta_de_valor(self, conta):
        _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))
        _processar(arq, dict(nosso_numero='900', codigo_ocorrencia='03',
                             valor_titulo='100.00', valor_pago='50.00'))
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert divergencia_valor(item) is None
        assert contar_situacoes(arq.itens.all())[VALOR_DIVERGENTE] == 0

    def test_tela_do_arquivo_mostra_alerta_e_filtro(self, conta, cliente):
        _boleto(conta, '900')
        _boleto(conta, '901')
        arq = _arquivo(conta, _header400('237'))
        _processar(arq,
                   dict(nosso_numero='900', valor_titulo='100.00', valor_pago='112.34'),
                   dict(nosso_numero='901', valor_titulo='100.00', valor_pago='100.00'))
        url = reverse('financeiro:detalhe_retorno', kwargs={'hid': encode_id(arq.pk)})

        r = cliente.get(url)
        html = r.content.decode()
        assert r.status_code == 200
        assert 'Valor pago diferente do valor do título' in html
        assert '?situacao=VALOR_DIVERGENTE' in html
        assert 'R$ 12,34 a mais' in html

        r = cliente.get(url + '?situacao=VALOR_DIVERGENTE')
        registros = r.context['registros']
        assert [i.nosso_numero for i, _ in registros] == ['900']
        assert r.context['filtro_situacao_rotulo'] == 'Valor divergente'
        chips = {f['chave']: f['quantidade'] for f in r.context['filtros_situacao']}
        assert chips[VALOR_DIVERGENTE] == 1

    def test_lista_de_arquivos_tem_contador_e_filtro(self, conta, cliente):
        _boleto(conta, '900')
        _boleto(conta, '901')
        arq_div = _arquivo(conta, _header400('237'), nome='DIV.RET')
        _processar(arq_div, dict(nosso_numero='900', valor_titulo='100.00', valor_pago='90.00'))
        arq_ok = _arquivo(conta, _header400('237'), nome='OK.RET')
        _processar(arq_ok, dict(nosso_numero='901', valor_titulo='100.00', valor_pago='100.00'))

        anotados = {a.pk: a.n_valor_divergente
                    for a in anotar_contadores(ArquivoRetorno.objects.all())}
        assert anotados == {arq_div.pk: 1, arq_ok.pk: 0}

        url = reverse('financeiro:listar_retornos')
        r = cliente.get(url)
        assert 'valor_divergente: 1' in r.content.decode()
        assert 'Com valor divergente' in r.content.decode()
        r = cliente.get(url + '?pendencia=valor_divergente')
        assert [a.pk for a in r.context['arquivos']] == [arq_div.pk]


# ---------------------------------------------------------------------------
# Decisão 8 — motivo lido do campo documentado do BRCobrança
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestMotivoDocumentado:

    def _recusa(self, conta, **extra):
        _boleto(conta, '900')
        arq = _arquivo(conta, _header400('237'))
        _processar(arq, dict(nosso_numero='900', codigo_ocorrencia='03', valor_titulo='100.00', **extra))
        return ItemRetorno.objects.get(arquivo_retorno=arq)

    def test_motivo_lido_de_motivo_ocorrencia_em_lista(self, conta):
        # Formato do BRCobrança: lista de códigos de 2 dígitos, sem os "00".
        item = self._recusa(conta, motivo_ocorrencia=['46', '48'])
        assert item.motivo_ocorrencia == '46,48'
        exp = explicar_recusa(item)
        assert exp['mapeado'] is True
        assert exp['motivos'][0][0] == 'O CPF ou CNPJ do comprador é inválido.'

    def test_campos_nao_documentados_sao_ignorados(self, conta):
        item = self._recusa(conta, motivo_rejeicao='46', motivos_ocorrencia=['48'])
        assert item.motivo_ocorrencia == ''

    def test_codigo_fora_do_mapa_febraban_orienta_consultar_o_banco(self, conta):
        item = self._recusa(conta, motivo_ocorrencia=['A4'])
        exp = explicar_recusa(item)
        assert exp['mapeado'] is False
        assert exp['motivos'][-1][1] == 'Consulte o banco.'
