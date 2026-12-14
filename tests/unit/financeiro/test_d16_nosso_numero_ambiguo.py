"""
D16 (HU-16/HU-23) — nosso número duplicado na mesma conta.

- O retorno desempata os boletos com o mesmo nosso número pelos dados do
  registro (carteira, convênio, número do documento); sobrando um, baixa.
- Continuando ambíguo, nada é baixado: o item fica aguardando conciliação
  manual, com a mensagem da D16 e os candidatos guardados.
- O operador escolhe o boleto na tela do retorno: a ocorrência é aplicada só
  nele, com isolamento por imobiliária, idempotência e LogAuditoria.
- A emissão não atribui um nosso número que outro boleto da conta já usa.
"""
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.urls import reverse

from core.models import AcessoUsuario, LogAuditoria
from financeiro.models import (
    ArquivoRetorno, ItemRetorno, StatusArquivoRetorno, StatusBoleto,
)
from financeiro.services.cnab_service import CNABService
from tests.fixtures.factories import (
    ContaBancariaFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
)


def _boleto(conta, nosso_numero, numero=1, **extra):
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


def _processar(arq, *registros):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {'retornos': [
        dict({
            'codigo_ocorrencia': '06',
            'data_ocorrencia': '2025-05-02',
            'data_credito': '2025-05-02',
        }, **r)
        for r in registros
    ]}
    with patch('financeiro.services.cnab_service.requests.post', return_value=resp):
        return CNABService().processar_retorno(arq)


def _liq(nn, valor, **extra):
    return dict(nosso_numero=nn, valor_titulo=str(valor), valor_pago=str(valor), **extra)


@pytest.fixture
def conta(db):
    # Bradesco: o nosso número gravado traz "carteira/sequencial-DV"
    return ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob A'), banco='237')


@pytest.mark.django_db
class TestDesempate:

    def test_desempata_pelo_numero_do_documento(self, conta):
        a = _boleto(conta, '000050', numero_documento='CT1-001')
        b = _boleto(conta, '50', numero_documento='CT2-001')
        arq = _arquivo(conta)

        _processar(arq, _liq('50', b.valor_atual, documento_numero='CT2-001'))

        a.refresh_from_db()
        b.refresh_from_db()
        assert b.pago is True
        assert a.pago is False
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert item.parcela == b
        assert item.aguardando_conciliacao is False
        assert item.numero_documento == 'CT2-001'

    def test_desempata_pela_carteira(self, conta):
        a = _boleto(conta, '06/00000000023-1', nosso_numero_formatado='06/00000000023-1',
                    nosso_numero_dv='1')
        b = _boleto(conta, '09/00000000023-1', nosso_numero_formatado='09/00000000023-1',
                    nosso_numero_dv='1')
        arq = _arquivo(conta)

        _processar(arq, _liq('000000000231', a.valor_atual, carteira='06'))

        a.refresh_from_db()
        b.refresh_from_db()
        assert a.pago is True
        assert b.pago is False

    def test_criterio_que_elimina_todos_e_ignorado(self, conta):
        _boleto(conta, '000060', numero_documento='X1')
        _boleto(conta, '60', numero_documento='X2')
        arq = _arquivo(conta)

        _processar(arq, _liq('60', '100.00', documento_numero='OUTRO'))

        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert item.aguardando_conciliacao is True
        assert item.parcelas_candidatas.count() == 2


@pytest.mark.django_db
class TestDivergencia:

    def test_ambiguo_nao_baixa_e_guarda_candidatos(self, conta):
        a = _boleto(conta, '000070')
        b = _boleto(conta, '70')
        arq = _arquivo(conta)

        res = _processar(arq, _liq('70', a.valor_atual))

        a.refresh_from_db()
        b.refresh_from_db()
        assert a.pago is False and b.pago is False
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert item.parcela is None
        assert item.processado is False
        assert item.aguardando_conciliacao is True
        assert set(item.parcelas_candidatas.values_list('pk', flat=True)) == {a.pk, b.pk}
        assert item.erro_processamento == (
            'Foram encontrados dois boletos com o mesmo nosso número nesta conta bancária. '
            'Nenhum pagamento foi registrado. Selecione o boleto correspondente para '
            'concluir a conciliação.'
        )
        assert res['registros_erro'] == 1
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRetorno.ERRO

    def test_mensagem_usa_numero_real_de_candidatos(self, conta):
        for nn in ('80', '080', '0080'):
            _boleto(conta, nn)
        arq = _arquivo(conta)

        _processar(arq, _liq('80', '100.00'))

        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert item.erro_processamento.startswith('Foram encontrados três boletos')

    def test_reprocessar_mantem_divergencia_contada(self, conta):
        _boleto(conta, '000071')
        _boleto(conta, '71')
        arq = _arquivo(conta)
        _processar(arq, _liq('71', '100.00'))
        res = _processar(arq, _liq('71', '100.00'))

        assert ItemRetorno.objects.filter(arquivo_retorno=arq).count() == 1
        assert res['registros_erro'] == 1

    def test_tela_mostra_candidatos(self, conta, client):
        a = _boleto(conta, '000072')
        _boleto(conta, '72')
        arq = _arquivo(conta)
        _processar(arq, _liq('72', a.valor_atual))
        client.force_login(User.objects.create_superuser('adm', 'adm@example.com', 'x'))

        from core.hashids_utils import encode_id
        resp = client.get(reverse('financeiro:detalhe_retorno', kwargs={'hid': encode_id(arq.pk)}))

        assert resp.status_code == 200
        html = resp.content.decode()
        assert 'Conciliação manual' in html
        assert 'Este é o boleto' in html
        assert 'Selecione o boleto correspondente' in html


@pytest.mark.django_db
class TestEscolhaManual:

    @pytest.fixture
    def cenario(self, conta):
        a = _boleto(conta, '000090')
        b = _boleto(conta, '90')
        arq = _arquivo(conta)
        _processar(arq, _liq('90', b.valor_atual))
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        usuario = User.objects.create_user('operador', password='x')
        AcessoUsuario.objects.create(
            usuario=usuario, imobiliaria=conta.imobiliaria,
            contabilidade=conta.imobiliaria.contabilidade,
        )
        return a, b, arq, item, usuario

    def _post(self, client, item, parcela_id):
        return client.post(
            reverse('financeiro:conciliar_item_retorno', kwargs={'item_id': item.pk}),
            {'parcela_id': parcela_id},
        )

    def test_escolha_aplica_liquidacao_so_no_boleto_escolhido(self, cenario, client):
        a, b, arq, item, usuario = cenario
        client.force_login(usuario)

        resp = self._post(client, item, b.pk)

        assert resp.status_code == 200, resp.content
        assert resp.json()['sucesso'] is True
        a.refresh_from_db()
        b.refresh_from_db()
        item.refresh_from_db()
        arq.refresh_from_db()
        assert b.pago is True
        assert a.pago is False
        assert item.parcela == b
        assert item.processado is True
        assert item.aguardando_conciliacao is False
        assert b.historico_pagamentos.count() == 1
        assert arq.status == StatusArquivoRetorno.PROCESSADO
        assert arq.registros_erro == 0
        assert arq.registros_processados == 1
        assert arq.valor_total_pago == b.valor_atual
        log = LogAuditoria.objects.get(acao='CNAB_RETORNO', entidade_pk=b.pk)
        assert log.usuario == usuario
        assert log.dados['candidatos'] == sorted([a.pk, b.pk])
        assert log.dados['item_retorno'] == item.pk

    def test_segunda_confirmacao_nao_aplica_de_novo(self, cenario, client):
        a, b, arq, item, usuario = cenario
        client.force_login(usuario)
        assert self._post(client, item, b.pk).status_code == 200

        resp = self._post(client, item, a.pk)

        assert resp.status_code == 409
        a.refresh_from_db()
        b.refresh_from_db()
        assert a.pago is False
        assert b.historico_pagamentos.count() == 1
        assert LogAuditoria.objects.filter(acao='CNAB_RETORNO').count() == 1

    def test_mesma_escolha_repetida_nao_duplica_pagamento(self, cenario, client):
        a, b, arq, item, usuario = cenario
        client.force_login(usuario)
        self._post(client, item, b.pk)

        resp = self._post(client, item, b.pk)

        assert resp.status_code == 409
        b.refresh_from_db()
        assert b.historico_pagamentos.count() == 1

    def test_usuario_de_outra_imobiliaria_recebe_404(self, cenario, client):
        a, b, arq, item, _ = cenario
        imob_b = ImobiliariaFactory(nome='Imob B')
        intruso = User.objects.create_user('intruso', password='x')
        AcessoUsuario.objects.create(
            usuario=intruso, imobiliaria=imob_b, contabilidade=imob_b.contabilidade,
        )
        client.force_login(intruso)

        resp = self._post(client, item, b.pk)

        assert resp.status_code == 404
        b.refresh_from_db()
        item.refresh_from_db()
        assert b.pago is False
        assert item.aguardando_conciliacao is True

    def test_parcela_que_nao_e_candidata_nao_e_aceita(self, cenario, client, conta):
        a, b, arq, item, usuario = cenario
        outra = _boleto(conta, '000091')
        client.force_login(usuario)

        resp = self._post(client, item, outra.pk)

        assert resp.status_code == 409
        outra.refresh_from_db()
        assert outra.pago is False

    def test_parcela_de_outra_imobiliaria_recebe_404(self, cenario, client):
        a, b, arq, item, usuario = cenario
        conta_b = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(nome='Imob B'), banco='237')
        alheia = _boleto(conta_b, '90')
        client.force_login(usuario)

        resp = self._post(client, item, alheia.pk)

        assert resp.status_code == 404
        alheia.refresh_from_db()
        assert alheia.pago is False

    def test_rejeicao_ambigua_aplicada_so_no_escolhido(self, conta, client):
        a = _boleto(conta, '000095')
        b = _boleto(conta, '95')
        arq = _arquivo(conta)
        _processar(arq, dict(nosso_numero='95', codigo_ocorrencia='03',
                             valor_titulo='100.00', valor_pago='0.00'))
        item = ItemRetorno.objects.get(arquivo_retorno=arq)
        assert 'Nenhum boleto foi alterado' in item.erro_processamento
        client.force_login(User.objects.create_superuser('adm', 'adm@example.com', 'x'))

        resp = self._post(client, item, a.pk)

        assert resp.status_code == 200
        a.refresh_from_db()
        b.refresh_from_db()
        assert a.motivo_rejeicao
        assert not b.motivo_rejeicao


@pytest.mark.django_db
class TestPrevencaoNaEmissao:

    def test_pula_sequencial_ja_usado_na_conta(self, conta):
        conta.nosso_numero_atual = 9
        conta.save(update_fields=['nosso_numero_atual'])
        # Boletos antigos com os sequenciais 10 e 11 (formatos diferentes)
        _boleto(conta, '06/00000000010-4', nosso_numero_formatado='06/00000000010-4',
                nosso_numero_dv='4')
        _boleto(conta, '00011')
        nova = _boleto(conta, '', numero=2, status_boleto=StatusBoleto.NAO_GERADO)

        numero = nova.obter_proximos_nosso_numero(conta)

        assert numero == 12
        conta.refresh_from_db()
        assert conta.nosso_numero_atual == 12

    def test_sequencial_de_outra_conta_nao_bloqueia(self, conta):
        outra = ContaBancariaFactory(imobiliaria=conta.imobiliaria, banco='237')
        _boleto(outra, '10')
        conta.nosso_numero_atual = 9
        conta.save(update_fields=['nosso_numero_atual'])
        nova = _boleto(conta, '', numero=2, status_boleto=StatusBoleto.NAO_GERADO)

        assert nova.obter_proximos_nosso_numero(conta) == 10

    def test_sequencial_que_so_contem_os_digitos_nao_bloqueia(self, conta):
        _boleto(conta, '110')   # contém "10", mas o sequencial é 110
        conta.nosso_numero_atual = 9
        conta.save(update_fields=['nosso_numero_atual'])
        nova = _boleto(conta, '', numero=2, status_boleto=StatusBoleto.NAO_GERADO)

        assert nova.obter_proximos_nosso_numero(conta) == 10

    def test_usa_contador_gravado_e_nao_o_da_memoria(self, conta):
        conta.nosso_numero_atual = 20
        conta.save(update_fields=['nosso_numero_atual'])
        copia_antiga = type(conta).objects.get(pk=conta.pk)
        copia_antiga.nosso_numero_atual = 5   # cópia desatualizada em memória
        nova = _boleto(conta, '', numero=2, status_boleto=StatusBoleto.NAO_GERADO)

        assert nova.obter_proximos_nosso_numero(copia_antiga) == 21
