"""
HU-16 / HU-23 (entrega 2 da revisão de UX) — resposta do banco (retorno CNAB).

- Bug 22: reprocessar um retorno com falha refaz só os registros que falharam,
  sem baixa nova para os já aplicados, e o status reflete o resultado.
- Bug 23: reimportar um .ret antigo não reaplica uma recusa a um boleto já
  reincluído em nova remessa.
- Bug 43: painel, lista e exportação usam a mesma contagem; recusa não conta
  como pagamento recebido nem como sucesso.
- Situação por registro (filtro), motivo da recusa em linguagem clara e ação.
- Cenário funcional da revisão: duas liquidações e uma divergência; corrigir e
  repetir o pendente sem gerar baixa nova para os dois anteriores.
"""
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from core.models import AcessoUsuario
from financeiro.models import (
    ArquivoRemessa, ArquivoRetorno, HistoricoPagamento, ItemRemessa, ItemRetorno,
    StatusArquivoRetorno, StatusBoleto,
)
from financeiro.services.cnab_service import CNABService
from financeiro.services.retorno_situacao import (
    MSG_OCORRENCIA_ANTERIOR, MSG_OCORRENCIA_REPETIDA, SITUACOES, contar_situacoes,
    explicar_recusa, normalizar_motivos, q_situacao, situacao_item,
)
from tests.fixtures.factories import (
    ArquivoRemessaFactory, ContaBancariaFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory,
)


def _boleto(conta, nosso_numero, numero=1, status=StatusBoleto.REGISTRADO):
    imovel = ImovelFactory(imobiliaria=conta.imobiliaria)
    contrato = ContratoFactory(imovel=imovel, imobiliaria=conta.imobiliaria)
    parcela = contrato.parcelas.get(numero_parcela=numero)
    type(parcela).objects.filter(pk=parcela.pk).update(
        status_boleto=status, nosso_numero=nosso_numero,
        valor_boleto=parcela.valor_atual, conta_bancaria=conta,
    )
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
        dict({'codigo_ocorrencia': '06', 'data_ocorrencia': '2025-05-02',
              'data_credito': '2025-05-02'}, **r)
        for r in registros
    ]}
    return resp


def _processar(arq, *registros):
    with patch('financeiro.services.cnab_service.requests.post', return_value=_resposta(*registros)):
        return CNABService().processar_retorno(arq)


def _liq(nn, valor):
    return dict(nosso_numero=nn, valor_titulo=str(valor), valor_pago=str(valor))


def _rej(nn, data='2025-05-02', motivo=None):
    r = dict(nosso_numero=nn, codigo_ocorrencia='03', data_ocorrencia=data, valor_titulo='100.00')
    if motivo is not None:
        r['motivo_ocorrencia'] = motivo
    return r


def _remessa(conta, parcela, dias_atras):
    arq = ArquivoRemessaFactory(conta_bancaria=conta)
    ArquivoRemessa.objects.filter(pk=arq.pk).update(
        data_geracao=timezone.now() - timedelta(days=dias_atras))
    return ItemRemessa.objects.create(
        arquivo_remessa=arq, parcela=parcela, nosso_numero=parcela.nosso_numero,
        valor=parcela.valor_atual, data_vencimento=parcela.data_vencimento,
    )


@pytest.fixture
def conta(db):
    return ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob A'), banco='237')


@pytest.fixture
def cliente(db, conta, client):
    user = User.objects.create_user(username='contadora', password='x')
    AcessoUsuario.objects.create(
        usuario=user, imobiliaria=conta.imobiliaria,
        contabilidade=conta.imobiliaria.contabilidade,
    )
    client.force_login(user)
    return client


# ---------------------------------------------------------------------------
# Bug 22 — reprocessamento
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestReprocessamento:

    def test_reprocessar_arquivo_com_erro_refaz_o_registro_que_falhou(self, conta):
        arq = _arquivo(conta)
        registro = _liq('900', '150.00')

        _processar(arq, registro)
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.ERRO
        assert arq.registros_erro == 1

        # Correção: o boleto passa a existir na conta
        p = _boleto(conta, '900')
        _processar(arq, registro)

        arq.refresh_from_db()
        p.refresh_from_db()
        assert p.pago is True
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert item.processado and item.parcela == p
        assert arq.status == StatusArquivoRetorno.PROCESSADO
        assert arq.registros_erro == 0
        assert arq.registros_processados == 1

    def test_reprocessar_sem_correcao_continua_com_erro(self, conta):
        arq = _arquivo(conta)
        _processar(arq, _liq('901', '150.00'))
        _processar(arq, _liq('901', '150.00'))
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.ERRO
        assert arq.registros_erro == 1
        assert ItemRetorno.objects.filter(arquivo_retorno=arq).count() == 1


@pytest.mark.django_db
class TestCenarioRevisao:
    """Duas liquidações e uma divergência; corrigir e repetir só o pendente."""

    def test_nao_encontrado_corrigido_e_repetido_pela_tela(self, conta, cliente):
        a = _boleto(conta, '101')
        b = _boleto(conta, '102')
        arq = _arquivo(conta)
        registros = (_liq('101', a.valor_atual), _liq('102', b.valor_atual), _liq('103', '300.00'))

        _processar(arq, *registros)
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.PROCESSADO_PARCIAL
        assert arq.pode_reprocessar is True
        assert HistoricoPagamento.objects.count() == 2

        c = _boleto(conta, '103')  # correção
        with patch('financeiro.services.cnab_service.requests.post',
                   return_value=_resposta(*registros)):
            resp = cliente.post(reverse('financeiro:processar_retorno',
                                        kwargs={'hid': encode_id(arq.pk)}))
        assert resp.status_code == 200, resp.content
        assert resp.json()['pagamentos_recebidos'] == 3

        arq.refresh_from_db()
        c.refresh_from_db()
        assert c.pago is True
        assert HistoricoPagamento.objects.count() == 3
        assert HistoricoPagamento.objects.filter(parcela=a).count() == 1
        assert HistoricoPagamento.objects.filter(parcela=b).count() == 1
        assert arq.status == StatusArquivoRetorno.PROCESSADO
        assert arq.registros_processados == 3 and arq.registros_erro == 0
        assert ItemRetorno.objects.filter(arquivo_retorno=arq).count() == 3

    def test_divergencia_d16_resolvida_pela_escolha(self, conta, cliente):
        a = _boleto(conta, '201')
        b = _boleto(conta, '202')
        d1 = _boleto(conta, '000203')
        _boleto(conta, '203')
        arq = _arquivo(conta)
        _processar(arq, _liq('201', a.valor_atual), _liq('202', b.valor_atual),
                   _liq('203', d1.valor_atual))
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.PROCESSADO_PARCIAL
        item = ItemRetorno.objects.get(arquivo_retorno=arq, aguardando_conciliacao=True)

        resp = cliente.post(reverse('financeiro:conciliar_item_retorno', args=[item.pk]),
                            {'parcela_id': d1.pk})
        assert resp.status_code == 200, resp.content

        arq.refresh_from_db()
        assert HistoricoPagamento.objects.count() == 3
        assert arq.status == StatusArquivoRetorno.PROCESSADO
        assert arq.registros_processados == 3 and arq.registros_erro == 0
        assert arq.valor_total_pago == a.valor_atual + b.valor_atual + d1.valor_atual

        # Reprocessar depois não gera baixa nova
        _processar(arq, _liq('201', a.valor_atual), _liq('202', b.valor_atual),
                   _liq('203', d1.valor_atual))
        assert HistoricoPagamento.objects.count() == 3


# ---------------------------------------------------------------------------
# Bug 23 — ocorrência antiga reimportada
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestOcorrenciaAntiga:

    def test_reimportar_recusa_nao_rejeita_boleto_reincluido(self, conta):
        p = _boleto(conta, '300')
        primeira = _remessa(conta, p, dias_atras=10)
        data_rej = (timezone.localdate() - timedelta(days=8)).isoformat()

        arq1 = _arquivo(conta, 'RET1.RET')
        _processar(arq1, _rej('300', data=data_rej))
        p.refresh_from_db()
        primeira.refresh_from_db()
        assert p.status_boleto == StatusBoleto.GERADO
        assert primeira.status == ItemRemessa.Status.REJEITADO

        # Reincluído em nova remessa e registrado
        nova = _remessa(conta, p, dias_atras=1)
        type(p).objects.filter(pk=p.pk).update(status_boleto=StatusBoleto.REGISTRADO)

        arq2 = _arquivo(conta, 'RET1-de-novo.RET')
        _processar(arq2, _rej('300', data=data_rej))

        p.refresh_from_db()
        nova.refresh_from_db()
        assert nova.status == ItemRemessa.Status.ATIVO
        assert p.status_boleto == StatusBoleto.REGISTRADO
        item = ItemRetorno.objects.get(arquivo_retorno=arq2)
        assert item.erro_processamento == MSG_OCORRENCIA_REPETIDA
        assert situacao_item(item) == 'JA_PROCESSADO'
        arq2.refresh_from_db()
        assert arq2.status == StatusArquivoRetorno.PROCESSADO

    def test_recusa_anterior_a_remessa_atual_nao_e_aplicada(self, conta):
        p = _boleto(conta, '301')
        atual = _remessa(conta, p, dias_atras=1)
        arq = _arquivo(conta)
        _processar(arq, _rej('301', data=(timezone.localdate() - timedelta(days=5)).isoformat()))

        p.refresh_from_db()
        atual.refresh_from_db()
        assert atual.status == ItemRemessa.Status.ATIVO
        assert p.status_boleto == StatusBoleto.REGISTRADO
        assert ItemRetorno.objects.get(arquivo_retorno=arq).erro_processamento == MSG_OCORRENCIA_ANTERIOR

    def test_entrada_antiga_nao_desfaz_baixa_mais_recente(self, conta):
        p = _boleto(conta, '302')
        arq_baixa = _arquivo(conta, 'BAIXA.RET')
        _processar(arq_baixa, dict(nosso_numero='302', codigo_ocorrencia='09',
                                   data_ocorrencia='2025-06-10'))
        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.BAIXADO

        arq_antigo = _arquivo(conta, 'ENTRADA.RET')
        _processar(arq_antigo, dict(nosso_numero='302', codigo_ocorrencia='02',
                                    data_ocorrencia='2025-06-01'))
        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.BAIXADO
        assert ItemRetorno.objects.get(arquivo_retorno=arq_antigo).erro_processamento == MSG_OCORRENCIA_ANTERIOR

    def test_recusa_nova_continua_sendo_aplicada(self, conta):
        p = _boleto(conta, '303')
        item_rem = _remessa(conta, p, dias_atras=5)
        arq = _arquivo(conta)
        _processar(arq, _rej('303', data=timezone.localdate().isoformat()))
        p.refresh_from_db()
        item_rem.refresh_from_db()
        assert p.status_boleto == StatusBoleto.GERADO
        assert item_rem.status == ItemRemessa.Status.REJEITADO


# ---------------------------------------------------------------------------
# Bug 43 — contagem única
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestContagemUnica:

    def _retorno_com_tres_recusas(self, conta):
        pagos = _boleto(conta, '400')
        for nn in ('401', '402', '403'):
            _boleto(conta, nn)
        arq = _arquivo(conta)
        _processar(arq, _liq('400', pagos.valor_atual),
                   _rej('401', motivo='46'), _rej('402', motivo='63'), _rej('403', motivo='99'))
        arq.refresh_from_db()
        return arq, pagos

    def test_recusas_nao_contam_como_pagamento(self, conta):
        arq, pago = self._retorno_com_tres_recusas(conta)
        c = contar_situacoes(arq.itens.all())
        assert c['PAGAMENTO_RECEBIDO'] == 1
        assert c['RECUSADO'] == 3
        assert c['percentual_sem_pendencia'] == 25
        assert c['valor_recebido'] == pago.valor_atual
        assert arq.valor_total_pago == pago.valor_atual

    def test_painel_lista_e_exportacao_batem(self, conta, cliente):
        arq, pago = self._retorno_com_tres_recusas(conta)

        painel = cliente.get(reverse('financeiro:retorno_painel'))
        assert painel.status_code == 200
        assert painel.context['kpi_boletos_liquidados'] == 1
        assert painel.context['kpi_rejeicoes'] == 3
        assert painel.context['kpi_taxa_sucesso'] == 25
        assert painel.context['kpi_valor_total_pago'] == pago.valor_atual

        lista = cliente.get(reverse('financeiro:listar_retornos'))
        linha = list(lista.context['arquivos'])[0]
        assert (linha.n_pagamentos, linha.n_recusados, linha.n_divergencias) == (1, 3, 0)

        api = cliente.get(reverse('financeiro:api_cnab_retornos')).json()['retornos'][0]
        assert (api['pagamentos_recebidos'], api['recusados'], api['divergencias']) == (1, 3, 0)


# ---------------------------------------------------------------------------
# Situação, motivo e ação
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestSituacao:

    def test_q_e_python_concordam(self, conta):
        a = _boleto(conta, '500')
        _boleto(conta, '501')
        _boleto(conta, '000502')
        _boleto(conta, '502')
        _boleto(conta, '504')
        arq = _arquivo(conta)
        _processar(arq,
                   _liq('500', a.valor_atual),
                   _liq('500', a.valor_atual),                      # já paga
                   dict(nosso_numero='501', codigo_ocorrencia='02'),  # entrada
                   _liq('502', '10.00'),                             # ambíguo
                   _liq('503', '10.00'),                             # não encontrado
                   _rej('504', motivo='46'),
                   dict(nosso_numero='504', codigo_ocorrencia='27'))  # tarifa
        itens = list(ItemRetorno.objects.filter(arquivo_retorno=arq))
        vistos = set()
        for chave in SITUACOES:
            ids = set(ItemRetorno.objects.filter(arquivo_retorno=arq)
                      .filter(q_situacao(chave)).values_list('pk', flat=True))
            assert ids == {i.pk for i in itens if situacao_item(i) == chave}, chave
            assert not (ids & vistos)
            vistos |= ids
        assert vistos == {i.pk for i in itens}
        assert {situacao_item(i) for i in itens} >= {
            'PAGAMENTO_RECEBIDO', 'JA_PROCESSADO', 'ENTRADA_CONFIRMADA', 'AGUARDANDO_ESCOLHA',
            'NAO_ENCONTRADO', 'RECUSADO', 'OUTROS',
        }

    def test_motivo_normalizado(self):
        assert normalizar_motivos('4648') == '46,48'
        assert normalizar_motivos(['46', '00', '48']) == '46,48'
        assert normalizar_motivos('0000000000') == ''
        assert normalizar_motivos('46 48') == '46,48'
        assert normalizar_motivos(None) == ''

    def test_explicar_recusa(self):
        item = ItemRetorno(codigo_ocorrencia='03', descricao_ocorrencia='Entrada Rejeitada',
                           tipo_ocorrencia='REJEICAO', motivo_ocorrencia='46')
        exp = explicar_recusa(item)
        assert exp['mapeado'] is True
        assert 'CPF' in exp['motivos'][0][0]
        assert exp['motivos'][0][1].startswith('Corrija o CPF do comprador')

        item.motivo_ocorrencia = '63'
        assert explicar_recusa(item)['motivos'][0][1] == (
            'O banco já tem este título: consulte antes de reenviar.')

        item.motivo_ocorrencia = '99'
        exp = explicar_recusa(item)
        assert exp['mapeado'] is False
        assert exp['motivos'] == [('Entrada Rejeitada (motivo 99).', 'Consulte o banco.')]
        assert '03' in exp['tecnico'] and '99' in exp['tecnico']

    def test_motivo_do_banco_e_gravado(self, conta):
        _boleto(conta, '600')
        arq = _arquivo(conta)
        _processar(arq, _rej('600', motivo=['46', '48']))
        assert ItemRetorno.objects.get(arquivo_retorno=arq).motivo_ocorrencia == '46,48'


@pytest.mark.django_db
class TestTelas:

    def test_detalhe_filtra_por_situacao_e_mostra_motivo_e_acao(self, conta, cliente):
        pago = _boleto(conta, '700')
        for nn in ('701', '702', '703'):
            _boleto(conta, nn)
        arq = _arquivo(conta)
        _processar(arq, _liq('700', pago.valor_atual),
                   _rej('701', motivo='46'), _rej('702', motivo='63'), _rej('703', motivo='99'))
        url = reverse('financeiro:detalhe_retorno', kwargs={'hid': encode_id(arq.pk)})

        resp = cliente.get(url, {'situacao': 'RECUSADO'})
        assert resp.status_code == 200
        assert len(resp.context['registros']) == 3
        html = resp.content.decode()
        assert 'Corrija o CPF do comprador' in html
        assert 'consulte antes de reenviar' in html
        assert 'Consulte o banco.' in html
        assert 'Recusado pelo banco' in html

        todos = cliente.get(url)
        assert len(todos.context['registros']) == 4
        assert {f['chave'] for f in todos.context['filtros_situacao']} == {
            'PAGAMENTO_RECEBIDO', 'RECUSADO'}

    def test_detalhe_mostra_botao_de_repetir(self, conta, cliente):
        arq = _arquivo(conta)
        _processar(arq, _liq('800', '10.00'))
        resp = cliente.get(reverse('financeiro:detalhe_retorno', kwargs={'hid': encode_id(arq.pk)}))
        assert 'Repetir 1 registro não aplicado' in resp.content.decode()

    def test_lista_filtra_por_banco_e_pendencia(self, conta, cliente):
        outra = ContaBancariaFactory(imobiliaria=conta.imobiliaria, banco='001')
        _boleto(conta, '900')
        arq_rec = _arquivo(conta, 'COM-RECUSA.RET')
        _processar(arq_rec, _rej('900', motivo='46'))
        arq_bb = _arquivo(outra, 'BB.RET')
        _processar(arq_bb, _liq('999', '10.00'))
        url = reverse('financeiro:listar_retornos')

        nomes = lambda r: {a.nome_arquivo for a in r.context['arquivos']}  # noqa: E731
        assert nomes(cliente.get(url, {'banco': '001'})) == {'BB.RET'}
        assert nomes(cliente.get(url, {'pendencia': 'recusas'})) == {'COM-RECUSA.RET'}
        assert nomes(cliente.get(url, {'status': 'ERRO'})) == {'BB.RET'}
        assert nomes(cliente.get(url, {'conta': str(conta.pk)})) == {'COM-RECUSA.RET'}

    def test_lista_e_api_nao_mostram_outra_imobiliaria(self, conta, cliente):
        outra = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob B'), banco='237')
        _arquivo(outra, 'DE-B.RET')
        _arquivo(conta, 'DE-A.RET')
        lista = cliente.get(reverse('financeiro:listar_retornos'))
        assert {a.nome_arquivo for a in lista.context['arquivos']} == {'DE-A.RET'}
        api = cliente.get(reverse('financeiro:api_cnab_retornos')).json()
        assert {r['nome_arquivo'] for r in api['retornos']} == {'DE-A.RET'}
