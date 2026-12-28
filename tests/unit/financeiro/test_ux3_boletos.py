"""
Revisão de UX, entrega 3 — boleto individual (HU-03), carnê (HU-07) e
segunda via (HU-08).

HU-03: situação do boleto separada (gerado, aguardando confirmação do banco,
registrado, recusado); a consulta não emite outro título; o 409 (CIP) grava a
conta para a fila de reprocessamento e bloqueia uma nova emissão manual.
HU-07: prévia do carnê vinda do servidor (sem gravar nada) e resultado separado
por situação, com a lista das falhas para "Repetir falhas".
HU-08: a tela da segunda via diz o que muda e se o boleto anterior continua válido.
"""
import base64
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse
from django.utils import timezone

from contratos.models import Contrato
from core.hashids_utils import encode_id
from financeiro.models import (
    ItemRemessa, Parcela, StatusArquivoRemessa, StatusBoleto, StatusCobranca, TipoParcela,
)
from financeiro.services.boleto_service import BoletoService
from financeiro.services.situacao_boleto import situacao_boleto
from tests.fixtures.factories import (
    ArquivoRemessaFactory, ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory,
    ImobiliariaFactory, ImovelFactory, ItemRemessaFactory,
)
from tests.fixtures.pdf import pdf_minimo

pytestmark = pytest.mark.django_db

CLIENT = 'financeiro.services.boleto_api_client.BoletoApiClient'
RESP_CIP = {'sucesso': False, 'motivo': 'cip', 'codigo': 409, 'erro': 'CIP'}


@pytest.fixture
def cli(client):
    from tests.fixtures.factories import UserFactory
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    return client


def _contrato(conta, **kw):
    return ContratoFactory(imovel=ImovelFactory(imobiliaria=conta.imobiliaria), **kw)


def _normais(contrato):
    return list(contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by('numero_parcela'))


def _com_boleto(parcela, conta, nosso_numero, status=StatusBoleto.GERADO, **kw):
    parcela.conta_bancaria = conta
    parcela.nosso_numero = nosso_numero
    parcela.status_boleto = status
    parcela.valor_boleto = parcela.valor_atual
    for k, v in kw.items():
        setattr(parcela, k, v)
    parcela.save()
    return parcela


# =============================================================================
# HU-03 — boleto individual
# =============================================================================

class TestHU03EmissaoAguardandoBanco:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        self.conta = ContaBancariaApiFactory(imobiliaria=ImobiliariaFactory(), principal=True)
        self.contrato = _contrato(self.conta)
        self.parcela = _normais(self.contrato)[0]

    def test_409_grava_conta_e_provedor_para_a_fila(self):
        with patch(f'{CLIENT}.registrar_cobranca', return_value=RESP_CIP):
            r = self.parcela.gerar_boleto(conta_bancaria=self.conta, enviar_email=False)
        assert r['aguardando_confirmacao'] is True
        self.parcela.refresh_from_db()
        assert self.parcela.status_cobranca == StatusCobranca.AGUARDANDO_CIP
        assert self.parcela.conta_bancaria_id == self.conta.pk
        assert self.parcela.provider == self.conta.provider
        assert not self.parcela.tem_boleto

    def test_fila_cip_reprocessa_parcela_do_409(self):
        from financeiro.tasks import reprocessar_fila_cip
        with patch(f'{CLIENT}.registrar_cobranca', return_value=RESP_CIP):
            self.parcela.gerar_boleto(conta_bancaria=self.conta, enviar_email=False)
        ok = {'sucesso': True, 'cobranca_id': 'CB1', 'nosso_numero': '777',
              'linha_digitavel': '1' * 47, 'codigo_barras': '2' * 44, 'valor': Decimal('1.00')}
        with patch(f'{CLIENT}.registrar_cobranca', return_value=ok) as reg:
            assert reprocessar_fila_cip()['reprocessadas'] == 1
        assert reg.call_count == 1
        self.parcela.refresh_from_db()
        assert self.parcela.nosso_numero == '777'
        assert self.parcela.status_boleto == StatusBoleto.REGISTRADO

    def test_nova_emissao_manual_nao_chama_o_banco_de_novo(self, cli):
        with patch(f'{CLIENT}.registrar_cobranca', return_value=RESP_CIP):
            self.parcela.gerar_boleto(conta_bancaria=self.conta, enviar_email=False)

        with patch(f'{CLIENT}.registrar_cobranca') as reg:
            resp = cli.post(reverse('financeiro:gerar_boleto', args=[encode_id(self.parcela.pk)]))
        assert resp.status_code == 400
        assert resp.json()['aguardando_confirmacao'] is True
        assert 'Consulte a situação' in resp.json()['erro']
        assert not reg.called

    def test_consulta_nao_emite_e_continua_aguardando(self, cli):
        with patch(f'{CLIENT}.registrar_cobranca', return_value=RESP_CIP):
            self.parcela.gerar_boleto(conta_bancaria=self.conta, enviar_email=False)

        url = reverse('financeiro:api_status_boleto', args=[encode_id(self.parcela.pk)])
        with patch(f'{CLIENT}.registrar_cobranca') as reg, \
                patch(f'{CLIENT}.consultar_cobranca') as cons:
            for _ in range(2):
                d = cli.get(url + '?banco=1').json()
                assert d['situacao']['codigo'] == 'AGUARDANDO_BANCO'
                assert d['situacao']['rotulo'] == 'Aguardando confirmação do banco'
                assert d['consulta_banco']['consultado'] is False
        assert not reg.called and not cons.called
        self.parcela.refresh_from_db()
        assert self.parcela.status_cobranca == StatusCobranca.AGUARDANDO_CIP
        assert not self.parcela.nosso_numero

    def test_consulta_de_titulo_registrado_so_le_o_gateway(self, cli):
        _com_boleto(self.parcela, self.conta, '900', status=StatusBoleto.REGISTRADO,
                    cobranca_id='CB9', provider=self.conta.provider,
                    status_cobranca=StatusCobranca.REGISTRADA)
        url = reverse('financeiro:api_status_boleto', args=[encode_id(self.parcela.pk)])
        with patch(f'{CLIENT}.registrar_cobranca') as reg, \
                patch(f'{CLIENT}.consultar_cobranca',
                      return_value={'sucesso': True, 'status': 'registrado'}) as cons:
            d = cli.get(url + '?banco=1').json()
        assert d['situacao']['codigo'] == 'REGISTRADO'
        assert d['consulta_banco'] == {
            'consultado': True, 'status_banco': 'registrado',
            'mensagem': 'Situação informada pelo banco: registrado.',
        }
        assert cons.call_count == 1 and not reg.called
        self.parcela.refresh_from_db()
        assert self.parcela.nosso_numero == '900'

    def test_detalhe_oferece_consulta_e_nao_gerar(self, cli):
        with patch(f'{CLIENT}.registrar_cobranca', return_value=RESP_CIP):
            self.parcela.gerar_boleto(conta_bancaria=self.conta, enviar_email=False)
        resp = cli.get(reverse('financeiro:detalhe_parcela', args=[encode_id(self.parcela.pk)]))
        html = resp.content.decode()
        assert resp.context['situacao_boleto']['codigo'] == 'AGUARDANDO_BANCO'
        assert 'btnConsultarSituacao' in html
        assert 'id="btnGerarBoleto"' not in html
        assert 'Segunda Via' not in html


class TestHU03SituacaoEmissaoLocal:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        self.conta = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), principal=True)
        self.contrato = _contrato(self.conta)
        self.parcela = _com_boleto(_normais(self.contrato)[0], self.conta, '12',
                                   data_geracao_boleto=timezone.now())

    def _item(self, status_arquivo, **kw):
        arquivo = ArquivoRemessaFactory(conta_bancaria=self.conta, status=status_arquivo)
        return ItemRemessaFactory(arquivo_remessa=arquivo, parcela=self.parcela, **kw)

    def test_sem_parcela_sem_boleto(self):
        p = _normais(self.contrato)[1]
        s = situacao_boleto(p)
        assert s['codigo'] == 'NAO_GERADO' and s['pode_gerar']

    def test_gerado_fora_de_arquivo(self):
        s = situacao_boleto(self.parcela)
        assert s['codigo'] == 'GERADO'
        assert s['rotulo'] == 'Boleto gerado'
        assert not s['pode_gerar'] and not s['pode_consultar']

    def test_em_arquivo_ainda_nao_enviado(self):
        self._item(StatusArquivoRemessa.GERADO)
        s = situacao_boleto(self.parcela)
        assert s['codigo'] == 'GERADO'
        assert 'ainda não foi marcado como enviado' in s['mensagem']

    def test_arquivo_enviado_aguarda_o_banco(self):
        self._item(StatusArquivoRemessa.ENVIADO)
        s = situacao_boleto(self.parcela)
        assert s['codigo'] == 'AGUARDANDO_BANCO'
        assert s['pode_consultar'] and not s['pode_gerar']

    def test_recusado_explica_motivo_e_correcao(self):
        self._item(StatusArquivoRemessa.ENVIADO, status=ItemRemessa.Status.REJEITADO,
                   motivo_rejeicao='CEP do pagador inválido')
        s = situacao_boleto(self.parcela)
        assert s['codigo'] == 'RECUSADO'
        assert s['motivo'] == 'CEP do pagador inválido'
        assert 'novo arquivo para enviar ao banco' in s['acao']

    def test_reenvio_depois_da_recusa_volta_a_aguardar(self):
        self._item(StatusArquivoRemessa.ENVIADO, status=ItemRemessa.Status.REJEITADO,
                   motivo_rejeicao='CEP inválido')
        novo = self._item(StatusArquivoRemessa.ENVIADO)
        novo.arquivo_remessa.data_geracao = timezone.now() + timedelta(minutes=1)
        novo.arquivo_remessa.save()
        assert situacao_boleto(self.parcela)['codigo'] == 'AGUARDANDO_BANCO'

    def test_registrado(self):
        self.parcela.status_boleto = StatusBoleto.REGISTRADO
        self.parcela.data_registro_boleto = timezone.now()
        self.parcela.save()
        assert situacao_boleto(self.parcela)['codigo'] == 'REGISTRADO'

    def test_detalhe_mostra_situacao_e_motivo(self, cli):
        self._item(StatusArquivoRemessa.ENVIADO, status=ItemRemessa.Status.REJEITADO,
                   motivo_rejeicao='CEP do pagador inválido')
        html = cli.get(
            reverse('financeiro:detalhe_parcela', args=[encode_id(self.parcela.pk)])
        ).content.decode()
        assert 'Situação do boleto' in html
        assert 'Recusado' in html
        assert 'CEP do pagador inválido' in html
        assert 'Como corrigir' in html


# =============================================================================
# HU-07 — carnê
# =============================================================================

def _lote_falso(falhar):
    """gerar_boletos_lote que grava todos, exceto as parcelas em `falhar`."""
    def _gerar(self, pares, *a, **kw):
        ok, motivos = [], {}
        for parcela, conta in pares:
            if parcela.numero_parcela in falhar:
                motivos[parcela.pk] = 'Dados do boleto inválidos: CEP do pagador'
                continue
            _com_boleto(parcela, conta, str(1000 + parcela.numero_parcela))
            ok.append(parcela.pk)
        return {'gerados': len(ok), 'erros': [], 'parcelas_ok': ok, 'erros_por_parcela': motivos}
    return _gerar


class TestHU07Carne:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        self.conta = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), principal=True,
                                          nosso_numero_atual=100)
        self.contrato = _contrato(self.conta, numero_parcelas=24)
        self.parcelas = _normais(self.contrato)
        assert len(self.parcelas) == 24
        self.url = reverse('financeiro:gerar_carne', kwargs={'contrato_id': self.contrato.pk})

    def _post(self, client, ids, **extra):
        return client.post(self.url, data=json.dumps({'parcelas': ids, **extra}),
                           content_type='application/json')

    def _bloqueia(self, numero):
        return patch.object(Contrato, 'pode_gerar_boleto',
                            lambda self, n: (n != numero, 'reajuste do ciclo 2 pendente'))

    def test_24_parcelas_separa_geradas_existentes_bloqueada_e_erro(self, cli):
        _com_boleto(self.parcelas[0], self.conta, '50')
        _com_boleto(self.parcelas[1], self.conta, '51')
        ids = [p.pk for p in self.parcelas]
        with self._bloqueia(24), \
                patch.object(BoletoService, 'gerar_boletos_lote', _lote_falso({23})):
            d = self._post(cli, ids).json()

        assert (d['gerados'], d['existentes'], d['bloqueados'], d['erros']) == (20, 2, 1, 1)
        por_numero = {r['numero_parcela']: r for r in d['resultados']}
        assert por_numero[23]['situacao'] == 'erro'
        assert por_numero[23]['erro'] == 'Dados do boleto inválidos: CEP do pagador'
        assert por_numero[24]['situacao'] == 'bloqueada'
        assert por_numero[1]['situacao'] == 'existente' and por_numero[1]['nosso_numero'] == '50'
        # "Repetir falhas" seleciona só a parcela com erro
        assert d['parcelas_com_erro'] == [self.parcelas[22].pk]
        assert '20 boleto(s) gerado(s), 2 já existente(s), 1 bloqueado(s) por reajuste, 1 com erro.' == d['mensagem']

    def test_bloqueio_em_cascata_aparece_no_resultado(self, cli):
        ids = [p.pk for p in self.parcelas[:6]]
        with self._bloqueia(4), \
                patch.object(BoletoService, 'gerar_boletos_lote', _lote_falso(set())):
            d = self._post(cli, ids).json()
        assert d['gerados'] == 3 and d['bloqueados'] == 3
        assert [r['situacao'] for r in d['resultados']] == ['gerada'] * 3 + ['bloqueada'] * 3
        assert 'parcela 4' in d['resultados'][4]['erro']

    def test_previa_mostra_intervalo_quantidade_e_valor_sem_gravar(self, cli):
        _com_boleto(self.parcelas[0], self.conta, '50')
        ids = [p.pk for p in self.parcelas[:6]]
        with self._bloqueia(6), \
                patch.object(BoletoService, 'gerar_boletos_lote') as lote:
            d = self._post(cli, ids, previa=True).json()
        assert not lote.called
        self.conta.refresh_from_db()
        assert self.conta.nosso_numero_atual == 100
        assert Parcela.objects.filter(contrato=self.contrato).exclude(nosso_numero='').count() == 1

        a_gerar = self.parcelas[1:5]
        assert d['previa'] is True and d['mensagem'] == 'Prévia: nenhum boleto foi gerado.'
        assert d['quantidade'] == 4
        assert d['intervalo']['primeira'] == 2 and d['intervalo']['ultima'] == 5
        assert Decimal(d['valor_total']) == sum(p.valor_atual for p in a_gerar)
        assert d['contagem'] == {'a_gerar': 4, 'existente': 1, 'bloqueada': 1, 'aguardando': 0, 'erro': 0}

    def test_previa_bate_com_a_geracao(self, cli):
        ids = [p.pk for p in self.parcelas[:8]]
        with patch.object(BoletoService, 'gerar_boletos_lote', _lote_falso(set())):
            prev = self._post(cli, ids, previa=True).json()
            d = self._post(cli, ids).json()
        previstos = [r['parcela_id'] for r in prev['resultados'] if r['situacao'] == 'a_gerar']
        gerados = [r['parcela_id'] for r in d['resultados'] if r['situacao'] == 'gerada']
        assert previstos == gerados and d['gerados'] == prev['quantidade']
        valor_gerado = sum(Parcela.objects.get(pk=pk).valor_boleto for pk in gerados)
        assert Decimal(prev['valor_total']) == valor_gerado

    def test_aguardando_banco_nao_e_reemitida_nem_repetida(self, cli):
        api = ContaBancariaApiFactory(imobiliaria=self.conta.imobiliaria, principal=False)
        p = self.parcelas[0]
        p.conta_bancaria = api
        p.provider = api.provider
        p.status_cobranca = StatusCobranca.AGUARDANDO_CIP
        p.save()
        with patch(f'{CLIENT}.registrar_cobranca') as reg:
            d = self._post(cli, [p.pk]).json()
        assert not reg.called
        assert d['aguardando'] == 1 and d['parcelas_com_erro'] == []

    def test_outra_imobiliaria_404(self, client):
        from tests.fixtures.factories import AcessoUsuarioFactory, UserFactory
        user = UserFactory(is_staff=False, is_superuser=False)
        AcessoUsuarioFactory(usuario=user)  # acesso a outra imobiliária
        client.force_login(user)
        resp = self._post(client, [self.parcelas[0].pk], previa=True)
        assert resp.status_code in (403, 404)
        assert 'resultados' not in resp.content.decode()


def _resposta_lote(falhar_posicoes):
    """requests.post falso do /api/boleto/multi: ecoa os boletos com erro nas posições dadas."""
    def _post(url, files=None, data=None, params=None, headers=None, timeout=None):
        boletos = json.loads(files['data'][1])
        info = []
        for i, b in enumerate(boletos):
            if i in falhar_posicoes:
                info.append({'nosso_numero': b['nosso_numero'], 'erro': 'CEP do pagador inválido'})
            else:
                info.append({'nosso_numero': b['nosso_numero'], 'linha_digitavel': f'LD{b["nosso_numero"]}'})
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            'content_base64': base64.b64encode(pdf_minimo('CARNE')).decode(),
            'boletos': info,
        }
        return resp
    return _post


class TestHU07RepetirFalhas:
    def test_dez_boletos_com_duas_falhas_e_repeticao(self, cli):
        conta = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), principal=True)
        contrato = _contrato(conta, numero_parcelas=10)
        parcelas = _normais(contrato)
        ids = [p.pk for p in parcelas]
        url = reverse('financeiro:gerar_carne', kwargs={'contrato_id': contrato.pk})

        with patch('financeiro.services.boleto_service.requests.post',
                   side_effect=_resposta_lote({3, 7})):
            d1 = cli.post(url, data=json.dumps({'parcelas': ids}),
                                   content_type='application/json').json()
        assert d1['gerados'] == 8 and d1['erros'] == 2
        falhas = d1['parcelas_com_erro']
        assert falhas == [parcelas[3].pk, parcelas[7].pk]
        assert all('CEP do pagador inválido' in r['erro'] for r in d1['resultados'] if r['situacao'] == 'erro')
        antes = dict(Parcela.objects.filter(pk__in=ids).exclude(nosso_numero='')
                     .values_list('pk', 'nosso_numero'))
        assert len(antes) == 8

        # "Repetir falhas": reenvia só as duas
        with patch('financeiro.services.boleto_service.requests.post',
                   side_effect=_resposta_lote(set())) as mock_post:
            d2 = cli.post(url, data=json.dumps({'parcelas': falhas}),
                                   content_type='application/json').json()
        assert d2['gerados'] == 2 and d2['erros'] == 0
        assert len(json.loads(mock_post.call_args.kwargs['files']['data'][1])) == 2

        depois = dict(Parcela.objects.filter(pk__in=ids).values_list('pk', 'nosso_numero'))
        assert all(depois[pk] == nn for pk, nn in antes.items())  # os 8 preservados
        assert len(set(depois.values())) == 10 and '' not in depois.values()


# =============================================================================
# HU-08 — segunda via
# =============================================================================

class TestHU08SegundaVia:
    @pytest.fixture(autouse=True)
    def _setup(self, db):
        self.conta = ContaBancariaFactory(imobiliaria=ImobiliariaFactory(), principal=True)
        self.contrato = _contrato(self.conta)
        self.parcela = _normais(self.contrato)[0]

    def _url(self):
        return reverse('financeiro:segunda_via_boleto', args=[encode_id(self.parcela.pk)])

    def test_em_dia_mesmo_titulo_mesmo_valor_e_anterior_valido(self, cli):
        _com_boleto(self.parcela, self.conta, '12')
        resp = cli.get(self._url())
        m = resp.context['mudancas']
        assert m['mesmo_titulo'] and not m['substitui_no_banco'] and not m['muda_vencimento']
        assert m['nosso_numero'] == '12'
        assert not m['muda_valor'] and m['anterior_valido']
        html = resp.content.decode()
        assert 'O boleto anterior continua válido.' in html
        assert 'Valor:</strong> não muda' in html
        assert 'btnBaixarSegundaVia' in html

    def test_vencida_muda_so_o_valor(self, cli):
        self.parcela.data_vencimento = timezone.localdate() - timedelta(days=40)
        self.parcela.save()
        _com_boleto(self.parcela, self.conta, '12')
        resp = cli.get(self._url())
        m = resp.context['mudancas']
        assert m['muda_valor'] and m['valor_novo'] == resp.context['valor_total']
        assert m['valor_novo'] > m['valor_anterior']
        assert not m['muda_vencimento'] and m['anterior_valido']
        assert 'Vencimento:</strong> não muda' in resp.content.decode()

    def test_reimpressao_mantem_nosso_numero(self, cli):
        _com_boleto(self.parcela, self.conta, '12')
        with patch.object(BoletoService, '_chamar_api_boleto',
                          return_value={'sucesso': True, 'pdf_content': b'%PDF'}) as api:
            resp = cli.get(self._url() + '?download=1')
        assert resp.status_code == 200
        dados = api.call_args.args[1]
        esperado = BoletoService()._montar_dados_boleto(self.parcela, self.conta, nosso_numero=12)[0]
        assert dados['nosso_numero'] == esperado['nosso_numero']
        self.parcela.refresh_from_db()
        assert self.parcela.nosso_numero == '12'
        self.conta.refresh_from_db()
        assert self.conta.nosso_numero_atual == 1

    def test_cancelado_avisa_que_anterior_nao_esta_ativo(self, cli):
        _com_boleto(self.parcela, self.conta, '12', status=StatusBoleto.CANCELADO)
        resp = cli.get(self._url())
        assert resp.context['mudancas']['anterior_valido'] is False
        html = resp.content.decode()
        assert 'O boleto anterior não está ativo' in html
        assert 'btnBaixarSegundaVia' not in html

    def test_sem_boleto_nao_oferece_segunda_via(self, cli):
        resp = cli.get(self._url())
        html = resp.content.decode()
        assert 'btnBaixarSegundaVia' not in html
        assert 'não há segunda via' in html
        assert 'nosso número será atribuído' not in html
        detalhe = cli.get(
            reverse('financeiro:detalhe_parcela', args=[encode_id(self.parcela.pk)])
        ).content.decode()
        assert 'Segunda Via' not in detalhe
