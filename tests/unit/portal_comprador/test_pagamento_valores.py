"""
Portal do Comprador — pagamento e valores (revisão do portal, itens 3, 4, 7,
15 a 19 e 21, além do extrato, das APIs com parâmetro inválido e da linha do
tempo).

- 2ª via e códigos de pagamento recusados para boleto cancelado, baixado ou
  protestado, parcela paga e contrato cancelado;
- 2ª via só por POST, uma por parcela de cada vez, com tempo limite e
  mensagem simples; a tela volta no mesmo filtro e página;
- a parcela vencida mostra o mesmo valor atualizado (D32) em todas as telas e
  APIs, com o valor original ao lado;
- detalhe do contrato, histórico e painel coerentes entre si;
- reajuste não aplicado não aparece como aplicado;
- comprovante com data local no formato do campo, valor atualizado sugerido,
  "Já paguei" só para vencida ou a vencer em 30 dias e limite de envios;
- "Meus boletos" abre no que está em aberto, vencidas primeiro.
"""
from datetime import date, datetime, time as dtime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from contratos.models import StatusContrato
from financeiro.models import StatusBoleto
from financeiro.services.boleto_service import BoletoService
from financeiro.services.valor_atualizado import valor_atualizado_parcela
from notificacoes.models import StatusNotificacao
from portal_comprador import views as portal_views
from portal_comprador.models import AcessoComprador, ComprovantePagamentoUpload
from tests.fixtures.factories import (
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    HistoricoPagamentoFactory,
    NotificacaoFactory,
    ReajusteFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'
BARRAS = '34191966100001025001790010435100479102015000'
PIX = '00020126580014br.gov.bcb.pix0136chave-pix-teste'
GERAR = 'financeiro.services.boleto_service.BoletoService.gerar_segunda_via'
BLOQUEADOS = [StatusBoleto.CANCELADO, StatusBoleto.BAIXADO, StatusBoleto.PROTESTADO]


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _hoje():
    return timezone.localdate()


def _emitir(parcela, dias, status=StatusBoleto.GERADO):
    parcela.data_vencimento = _hoje() + timedelta(days=dias)
    parcela.nosso_numero = f'NN{parcela.pk}'
    parcela.status_boleto = status
    parcela.linha_digitavel = LINHA
    parcela.codigo_barras = BARRAS
    parcela.pix_copia_cola = PIX
    parcela.boleto_pdf_db = b'%PDF-1.4 boleto'
    parcela.save()
    return parcela


@pytest.fixture
def cenario(client):
    comprador = CompradorFactory()
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    client.force_login(acesso.usuario)
    contrato = ContratoFactory(comprador=comprador, numero_contrato='CTR-VAL')
    ContaBancariaFactory(imobiliaria=contrato.imobiliaria)
    parcelas = list(contrato.parcelas.order_by('numero_parcela'))
    return {'client': client, 'comprador': comprador, 'acesso': acesso,
            'contrato': contrato, 'parcelas': parcelas}


def _vencida(cenario, status=StatusBoleto.GERADO, dias=-20, indice=0):
    return _emitir(cenario['parcelas'][indice], dias, status)


def _va(parcela):
    parcela.refresh_from_db()
    return valor_atualizado_parcela(parcela, _hoje())


def _cancelar_contrato(contrato):
    type(contrato).objects.filter(pk=contrato.pk).update(status=StatusContrato.CANCELADO)


def _url_sv(pk):
    return reverse('portal_comprador:download_segunda_via', args=[pk])


# =============================================================================
# Item 3 — 2ª via recusada para boleto cancelado/baixado/protestado
# =============================================================================

class TestSegundaViaRecusada:
    @pytest.mark.parametrize('status', BLOQUEADOS)
    def test_api_recusa_boleto_cancelado_baixado_protestado(self, cenario, status):
        p = _vencida(cenario, status)
        resp = cenario['client'].post(
            reverse('portal_comprador:api_portal_segunda_via', args=[p.pk]))
        assert resp.status_code == 400
        assert 'cancelado, baixado ou protestado' in resp.json()['erro']

    @pytest.mark.parametrize('status', BLOQUEADOS)
    def test_download_nao_gera(self, cenario, status):
        p = _vencida(cenario, status)
        with patch(GERAR) as m:
            resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        m.assert_not_called()
        assert resp.status_code == 400
        assert 'imobiliária' in resp.json()['erro']

    def test_contrato_cancelado_nao_gera(self, cenario):
        p = _vencida(cenario)
        _cancelar_contrato(cenario['contrato'])
        with patch(GERAR) as m:
            resp = cenario['client'].post(_url_sv(p.pk))
        m.assert_not_called()
        assert resp.status_code == 302

    def test_tela_nao_oferece_2via_de_boleto_protestado(self, cenario):
        p = _vencida(cenario, StatusBoleto.PROTESTADO)
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-segunda-via="{p.pk}"' not in html
        assert LINHA not in html and PIX not in html
        assert 'protestado' in html

    def test_pdf_original_de_boleto_protestado_bloqueado(self, cenario):
        p = _vencida(cenario, StatusBoleto.PROTESTADO, dias=5)
        resp = cenario['client'].get(reverse('portal_comprador:visualizar_boleto', args=[p.pk]))
        assert resp.status_code == 410


# =============================================================================
# Item 4 — APIs não devolvem código de pagamento que não vale
# =============================================================================

class TestApisSemCodigoDePagamento:
    @pytest.mark.parametrize('status', BLOQUEADOS)
    def test_api_boletos(self, cenario, status):
        bloqueado = _vencida(cenario, status, indice=0)
        valido = _vencida(cenario, StatusBoleto.GERADO, dias=5, indice=1)
        dados = {b['id']: b for b in cenario['client'].get(
            reverse('portal_comprador:api_portal_boletos')).json()['boletos']}
        assert dados[bloqueado.pk]['linha_digitavel'] == ''
        assert dados[bloqueado.pk]['pode_pagar'] is False
        assert dados[bloqueado.pk]['url_download'] == ''
        assert dados[valido.pk]['linha_digitavel'] == LINHA
        assert dados[valido.pk]['pode_pagar'] is True

    def test_api_boletos_parcela_paga_e_contrato_cancelado(self, cenario):
        paga = _vencida(cenario, indice=0)
        paga.pago = True
        paga.data_pagamento = _hoje()
        paga.valor_pago = paga.valor_atual
        paga.save()
        outro = ContratoFactory(comprador=cenario['comprador'])
        p_cancelado = _emitir(outro.parcelas.order_by('numero_parcela').first(), -3)
        _cancelar_contrato(outro)
        dados = {b['id']: b for b in cenario['client'].get(
            reverse('portal_comprador:api_portal_boletos')).json()['boletos']}
        assert dados[paga.pk]['linha_digitavel'] == ''
        assert dados[p_cancelado.pk]['linha_digitavel'] == ''

    @pytest.mark.parametrize('status', BLOQUEADOS)
    def test_api_vencimentos(self, cenario, status):
        p = _vencida(cenario, status)
        dados = {v['id']: v for v in cenario['client'].get(
            reverse('portal_comprador:api_portal_vencimentos')).json()['parcelas']}
        assert dados[p.pk]['linha_digitavel'] == ''
        assert dados[p.pk]['pode_pagar'] is False

    @pytest.mark.parametrize('status', BLOQUEADOS)
    def test_linha_digitavel_recusada(self, cenario, status):
        p = _vencida(cenario, status)
        resp = cenario['client'].get(
            reverse('portal_comprador:api_portal_linha_digitavel', args=[p.pk]))
        assert resp.status_code == 400
        corpo = resp.content.decode()
        assert LINHA not in corpo and BARRAS not in corpo

    def test_linha_digitavel_parcela_paga_e_contrato_cancelado(self, cenario):
        p = _vencida(cenario)
        p.pago = True
        p.save()
        url = reverse('portal_comprador:api_portal_linha_digitavel', args=[p.pk])
        assert cenario['client'].get(url).status_code == 400
        q = _vencida(cenario, indice=1)
        _cancelar_contrato(cenario['contrato'])
        resp = cenario['client'].get(
            reverse('portal_comprador:api_portal_linha_digitavel', args=[q.pk]))
        assert resp.status_code == 400
        assert BARRAS not in resp.content.decode()

    def test_linha_digitavel_valida_devolve_codigos_e_valores(self, cenario):
        p = _vencida(cenario)
        data = cenario['client'].get(
            reverse('portal_comprador:api_portal_linha_digitavel', args=[p.pk])).json()
        assert data['linha_digitavel'] == LINHA and data['codigo_barras'] == BARRAS
        va = _va(p)
        assert Decimal(str(data['valor'])) == p.valor_atual  # campo antigo mantido
        assert Decimal(str(data['valor_original'])) == p.valor_atual
        assert Decimal(str(data['valor_atualizado'])) == va.total

    def test_link_publico_de_boleto_protestado_recusado(self, cenario):
        p = _vencida(cenario, StatusBoleto.PROTESTADO)
        resp = cenario['client'].post(
            reverse('portal_comprador:api_portal_link_publico', args=[p.pk]))
        assert resp.status_code == 400


# =============================================================================
# Item 7 — 2ª via: POST, trava por parcela, botão, filtro e tempo limite
# =============================================================================

class TestGeracaoSegundaVia:
    def test_get_nao_gera(self, cenario):
        p = _vencida(cenario)
        with patch(GERAR) as m:
            resp = cenario['client'].get(_url_sv(p.pk))
        assert resp.status_code == 405
        m.assert_not_called()

    def test_post_sem_csrf_recusado(self, cenario):
        from django.test import Client
        p = _vencida(cenario)
        c = Client(enforce_csrf_checks=True)
        c.force_login(cenario['acesso'].usuario)
        with patch(GERAR) as m:
            resp = c.post(_url_sv(p.pk))
        assert resp.status_code == 403
        m.assert_not_called()

    def test_post_gera_pdf_e_libera_a_trava(self, cenario):
        p = _vencida(cenario)
        with patch(GERAR, return_value={'sucesso': True, 'pdf_content': b'%PDF-1.4 x'}):
            resp = cenario['client'].post(_url_sv(p.pk))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert cache.get(portal_views._chave_trava_segunda_via(p.pk)) is None

    def test_segundo_pedido_simultaneo_recebe_aguarde(self, cenario):
        p = _vencida(cenario)
        cache.add(portal_views._chave_trava_segunda_via(p.pk), 1, timeout=60)
        with patch(GERAR) as m:
            resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        m.assert_not_called()
        assert resp.status_code == 409
        assert 'já está sendo gerada' in resp.json()['erro']

    def test_pedido_dentro_da_geracao_e_recusado(self, cenario):
        """Durante a geração a trava existe; um segundo pedido feito ali é recusado."""
        p = _vencida(cenario)
        client = cenario['client']
        respostas = []

        def gerar(*args, **kwargs):
            respostas.append(client.post(_url_sv(p.pk), HTTP_ACCEPT='application/json'))
            return {'sucesso': True, 'pdf_content': b'%PDF'}

        with patch(GERAR, side_effect=gerar) as m:
            resp = client.post(_url_sv(p.pk))
        assert resp.status_code == 200
        assert m.call_count == 1
        assert respostas[0].status_code == 409

    def test_trava_liberada_mesmo_com_erro(self, cenario):
        p = _vencida(cenario)
        with patch(GERAR, side_effect=RuntimeError('falha interna xyz')):
            resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        assert resp.status_code == 503
        assert 'xyz' not in resp.json()['erro']
        assert cache.get(portal_views._chave_trava_segunda_via(p.pk)) is None

    def test_falha_tem_mensagem_simples_e_registra_no_log(self, cenario, caplog):
        p = _vencida(cenario)
        with patch(GERAR, return_value={'sucesso': False, 'erro': 'Timeout ao gerar boleto'}):
            with caplog.at_level('WARNING', logger='portal_comprador.views'):
                resp = cenario['client'].post(_url_sv(p.pk), HTTP_ACCEPT='application/json')
        erro = resp.json()['erro']
        assert resp.status_code == 503
        assert 'Timeout' not in erro and 'Tente de novo' in erro
        assert any('Timeout ao gerar boleto' in r.getMessage() for r in caplog.records)

    def test_sem_js_volta_no_mesmo_filtro_e_pagina(self, cenario):
        p = _vencida(cenario)
        with patch(GERAR, return_value={'sucesso': False}):
            resp = cenario['client'].post(
                _url_sv(p.pk), {'status': 'vencidos', 'contrato': str(cenario['contrato'].pk),
                                'page': '2'})
        assert resp.status_code == 302
        assert resp.url.startswith(reverse('portal_comprador:meus_boletos'))
        assert 'status=vencidos' in resp.url and 'page=2' in resp.url
        assert f'contrato={cenario["contrato"].pk}' in resp.url

    def test_filtro_invalido_e_ignorado(self, cenario):
        p = _vencida(cenario)
        with patch(GERAR, return_value={'sucesso': False}):
            resp = cenario['client'].post(
                _url_sv(p.pk), {'status': 'https://x', 'page': 'abc'})
        assert resp.url == reverse('portal_comprador:meus_boletos')

    def test_portal_usa_tempo_limite_menor_que_o_gunicorn(self, cenario):
        p = _vencida(cenario)
        visto = {}

        def gerar(servico, parcela, conta, data_referencia=None):
            visto.update(timeout=servico.timeout, tentativas=servico.max_tentativas,
                         acordar=servico.cold_start_wait)
            return {'sucesso': True, 'pdf_content': b'%PDF'}

        with patch.object(BoletoService, 'gerar_segunda_via', autospec=True, side_effect=gerar):
            cenario['client'].post(_url_sv(p.pk))
        assert visto['timeout'] <= 60
        # pior caso: todas as tentativas no limite + espera do serviço acordar
        assert visto['timeout'] * visto['tentativas'] + visto['acordar'] < 120

    def test_espera_do_cold_start_respeita_a_instancia(self):
        servico = BoletoService()
        servico.cold_start_wait = 0
        with patch('financeiro.services.boleto_service.requests.get') as m:
            assert servico._aguardar_api_acordar() is False
        m.assert_not_called()

    def test_botao_fica_desabilitado_ate_a_resposta(self, cenario):
        _vencida(cenario)
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert '/segunda-via/' in html
        assert "'Accept': 'application/json'" in html
        # não reabilita por tempo (antes: setTimeout de 3 s)
        assert 'setTimeout(function () { btn.disabled = false' not in html


# =============================================================================
# Item 15 — mesmo valor atualizado em todas as telas e APIs, com rótulo
# =============================================================================

class TestValorAtualizadoConsistente:
    def test_telas_mostram_o_mesmo_valor_atualizado_e_o_original(self, cenario):
        from core.templatetags.format_filters import moeda
        p = _vencida(cenario)
        va = _va(p)
        assert va.total > p.valor_atual
        total, original = moeda(va.total), moeda(p.valor_atual)
        c = cenario['client']
        for url in (reverse('portal_comprador:dashboard'),
                    reverse('portal_comprador:meus_boletos'),
                    reverse('portal_comprador:detalhe_contrato', args=[cenario['contrato'].pk])):
            html = c.get(url).content.decode()
            assert total in html, url
            assert 'valor atualizado' in html.lower(), url
            assert 'valor original' in html.lower(), url
            assert original in html, url

    def test_comprovante_sugere_o_valor_atualizado(self, cenario):
        p = _vencida(cenario)
        resp = cenario['client'].get(reverse('portal_comprador:upload_comprovante', args=[p.pk]))
        assert resp.context['form'].initial['valor_informado'] == _va(p).total
        assert 'Valor original' in resp.content.decode()

    def test_apis_trazem_valor_original_e_atualizado(self, cenario):
        p = _vencida(cenario)
        va = _va(p)
        c = cenario['client']
        parcelas = {x['id']: x for x in c.get(reverse(
            'portal_comprador:api_parcelas_contrato', args=[cenario['contrato'].pk])).json()['parcelas']}
        boletos = {x['id']: x for x in c.get(
            reverse('portal_comprador:api_portal_boletos')).json()['boletos']}
        venc = {x['id']: x for x in c.get(
            reverse('portal_comprador:api_portal_vencimentos')).json()['parcelas']}
        for fonte in (parcelas, boletos, venc):
            assert Decimal(str(fonte[p.pk]['valor_original'])) == p.valor_atual
            assert Decimal(str(fonte[p.pk]['valor_atualizado'])) == va.total
        # campos antigos mantêm o significado (valor da parcela)
        assert Decimal(str(parcelas[p.pk]['valor'])) == p.valor_atual
        assert Decimal(str(boletos[p.pk]['valor_atual'])) == p.valor_atual

    def test_parcela_a_vencer_tem_atualizado_igual_ao_original(self, cenario):
        p = _vencida(cenario, dias=10)
        venc = {x['id']: x for x in cenario['client'].get(reverse(
            'portal_comprador:api_parcelas_contrato', args=[cenario['contrato'].pk])).json()['parcelas']}
        assert venc[p.pk]['valor_atualizado'] == venc[p.pk]['valor_original']


# =============================================================================
# Item 16 — detalhe do contrato
# =============================================================================

class TestDetalheContrato:
    def test_contrato_cancelado_saldo_zero_e_pendentes_zero(self, cenario):
        _vencida(cenario)
        _cancelar_contrato(cenario['contrato'])
        resp = cenario['client'].get(
            reverse('portal_comprador:detalhe_contrato', args=[cenario['contrato'].pk]))
        assert resp.context['stats_parcelas']['pendentes'] == 0
        assert resp.context['resumo_financeiro']['saldo_devedor'] == 0
        assert 'Contrato encerrado' in resp.content.decode()

    def test_ja_pago_le_total_pago(self, cenario):
        from core.templatetags.format_filters import moeda
        p = cenario['parcelas'][0]
        p.pago = True
        p.valor_pago = Decimal('1234.56')
        p.data_pagamento = _hoje()
        p.save()
        resp = cenario['client'].get(
            reverse('portal_comprador:detalhe_contrato', args=[cenario['contrato'].pk]))
        html = resp.content.decode()
        total_pago = resp.context['resumo_financeiro']['total_pago']
        assert total_pago == Decimal('1234.56') + cenario['contrato'].valor_entrada
        assert 'Já Pago' in html and moeda(total_pago) in html


# =============================================================================
# Item 17 — histórico e contadores do painel
# =============================================================================

class TestHistoricoEPainel:
    def test_parcela_paga_sem_registro_aparece_no_historico(self, cenario):
        p = cenario['parcelas'][0]
        p.pago = True
        p.valor_pago = p.valor_atual
        p.data_pagamento = _hoje()
        p.save()
        resp = cenario['client'].get(reverse('portal_comprador:historico_unificado'))
        html = resp.content.decode()
        assert 'Nenhum pagamento registrado' not in html
        assert resp.context['total_pagamentos'] == 1
        assert resp.context['pagamentos'][0]['parcela'].pk == p.pk

    def test_registro_e_parcela_paga_nao_duplicam(self, cenario):
        p = cenario['parcelas'][0]
        p.pago = True
        p.valor_pago = p.valor_atual
        p.data_pagamento = _hoje()
        p.save()
        HistoricoPagamentoFactory(parcela=p, forma_pagamento='PIX')
        resp = cenario['client'].get(reverse('portal_comprador:historico_unificado'))
        assert resp.context['total_pagamentos'] == 1

    def test_contadores_com_um_so_escopo(self, cenario):
        c = cenario['client']
        comprador = cenario['comprador']
        _vencida(cenario, indice=0)
        quitado = ContratoFactory(comprador=comprador, status=StatusContrato.QUITADO)
        quitado.parcelas.update(pago=True, data_pagamento=_hoje(), valor_pago=Decimal('10'))
        cancelado = ContratoFactory(comprador=comprador)
        cancelado.parcelas.filter(numero_parcela=1).update(pago=True, data_pagamento=_hoje())
        _cancelar_contrato(cancelado)

        ctx = c.get(reverse('portal_comprador:dashboard')).context
        sc, sp = ctx['stats_contratos'], ctx['stats_parcelas']
        # quitado conta nos contratos e nas pagas; cancelado em nenhum
        assert sc['total'] == 2
        assert sp['pagas'] == quitado.parcelas.count()
        assert sp['a_vencer'] + sp['vencidas'] == sp['pendentes']
        boletos = c.get(reverse('portal_comprador:meus_boletos')).context['stats']
        assert sp['a_vencer'] == boletos['a_pagar']
        assert sp['vencidas'] == boletos['vencidos']
        html = c.get(reverse('portal_comprador:dashboard')).content.decode()
        assert 'A vencer' in html and '>Pendentes<' not in html


# =============================================================================
# Item 18 — reajuste não aplicado
# =============================================================================

class TestReajusteNaoAplicado:
    def _reajustes(self, contrato):
        aplicado = ReajusteFactory(contrato=contrato, indice_tipo='IPCA', aplicado=True,
                                   data_reajuste=_hoje() - timedelta(days=40))
        pendente = ReajusteFactory(contrato=contrato, indice_tipo='IGPM', aplicado=False,
                                   ciclo=3, data_reajuste=_hoje() - timedelta(days=5))
        return aplicado, pendente

    def test_historico(self, cenario):
        aplicado, pendente = self._reajustes(cenario['contrato'])
        resp = cenario['client'].get(reverse('portal_comprador:historico_unificado'))
        ids = [r.pk for r in resp.context['reajustes']]
        assert aplicado.pk in ids and pendente.pk not in ids

    def test_linha_do_tempo(self, cenario):
        self._reajustes(cenario['contrato'])
        resp = cenario['client'].get(
            reverse('portal_comprador:portal_timeline', args=[cenario['contrato'].pk]))
        titulos = [e['titulo'] for e in resp.context['eventos']]
        assert any('IPCA' in t for t in titulos)
        assert not any('IGPM' in t for t in titulos)

    def test_extrato_pdf(self, cenario):
        self._reajustes(cenario['contrato'])
        from reportlab import platypus
        tabelas = []
        real = platypus.Table

        def captura(dados, *a, **k):
            tabelas.append(dados)
            return real(dados, *a, **k)

        with patch.object(platypus, 'Table', side_effect=captura):
            resp = cenario['client'].get(
                reverse('portal_comprador:portal_timeline_pdf', args=[cenario['contrato'].pk]))
        assert resp.status_code == 200
        linhas = list(tabelas[0][1:])
        assert any(linha[2] == 'IPCA' for linha in linhas)
        assert not any(linha[2] == 'IGPM' for linha in linhas)


# =============================================================================
# Item 19 — comprovante
# =============================================================================

def _post_comprovante(client, parcela):
    return client.post(
        reverse('portal_comprador:upload_comprovante', args=[parcela.pk]),
        {'valor_informado': '10.00', 'data_pagamento_informada': _hoje().isoformat(),
         'forma_pagamento': 'PIX',
         'comprovante': SimpleUploadedFile('c.pdf', b'%PDF-1.4 teste', content_type='application/pdf')})


class TestComprovante:
    def test_data_no_formato_do_campo_date(self, cenario):
        p = _vencida(cenario)
        html = cenario['client'].get(
            reverse('portal_comprador:upload_comprovante', args=[p.pk])).content.decode()
        assert f'value="{_hoje().isoformat()}"' in html

    def test_data_padrao_e_local_e_nao_utc(self, cenario):
        p = _vencida(cenario)
        hoje = _hoje()
        # 01:00 UTC do dia seguinte = 22:00 do dia em São Paulo (UTC-3)
        instante = datetime.combine(hoje + timedelta(days=1), dtime(1, 0), tzinfo=dt_timezone.utc)
        with patch('django.utils.timezone.now', return_value=instante):
            resp = cenario['client'].get(
                reverse('portal_comprador:upload_comprovante', args=[p.pk]))
        assert resp.context['form'].initial['data_pagamento_informada'] == hoje

    def test_ja_paguei_so_para_vencida_ou_proxima(self, cenario):
        vencida = _vencida(cenario, indice=0)
        proxima = _vencida(cenario, dias=20, indice=1)
        distante = _vencida(cenario, dias=200, indice=2)
        resp = cenario['client'].get(reverse('portal_comprador:meus_boletos') + '?status=todos')
        por_pk = {p.pk: p for p in resp.context['parcelas']}
        assert por_pk[vencida.pk].pode_enviar_comprovante
        assert por_pk[proxima.pk].pode_enviar_comprovante
        assert not por_pk[distante.pk].pode_enviar_comprovante
        html = resp.content.decode()
        url = reverse('portal_comprador:upload_comprovante', args=[distante.pk])
        assert f'href="{url}"' not in html

    def test_parcela_distante_nao_recebe_comprovante(self, cenario):
        distante = _vencida(cenario, dias=200)
        resp = _post_comprovante(cenario['client'], distante)
        assert resp.status_code == 302
        assert not ComprovantePagamentoUpload.objects.filter(parcela=distante).exists()

    def test_envio_conta_no_limite(self, cenario):
        p = _vencida(cenario)
        resp = _post_comprovante(cenario['client'], p)
        assert resp.status_code == 302
        assert ComprovantePagamentoUpload.objects.filter(parcela=p).count() == 1
        chave = 'portal_rl:' + portal_views.chave_limite_comprovantes(cenario['acesso'].usuario)
        assert cache.get(chave) == 1

    def test_limite_de_envios_por_conta(self, cenario):
        p = _vencida(cenario)
        chave = 'portal_rl:' + portal_views.chave_limite_comprovantes(cenario['acesso'].usuario)
        cache.set(chave, portal_views.LIMITE_COMPROVANTES_POR_HORA, timeout=3600)
        resp = _post_comprovante(cenario['client'], p)
        assert resp.status_code == 302
        assert not ComprovantePagamentoUpload.objects.filter(parcela=p).exists()
        msgs = [str(m) for m in resp.wsgi_request._messages]
        assert any('muitos comprovantes' in m for m in msgs)


# =============================================================================
# Item 21 — "Meus boletos" abre no que está em aberto
# =============================================================================

class TestMeusBoletosPadrao:
    def test_abre_em_aberto_vencidas_primeiro(self, cenario):
        ps = cenario['parcelas']
        antiga = _emitir(ps[0], -40)
        recente = _emitir(ps[1], -5)
        paga = ps[2]
        paga.pago = True
        paga.data_pagamento = _hoje()
        paga.save()
        resp = cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert resp.context['status_filtro'] == 'em_aberto'
        lista = list(resp.context['parcelas'])
        assert [p.pk for p in lista[:2]] == [antiga.pk, recente.pk]
        assert paga.pk not in [p.pk for p in lista]
        datas = [p.data_vencimento for p in lista]
        assert datas == sorted(datas)

    def test_sem_nada_em_aberto_mostra_todos(self, cenario):
        cenario['contrato'].parcelas.update(pago=True, data_pagamento=_hoje())
        resp = cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert resp.context['status_filtro'] == 'todos'

    def test_vencida_sem_boleto_diz_venceu(self, cenario):
        p = cenario['parcelas'][0]
        p.data_vencimento = _hoje() - timedelta(days=3)
        p.save()
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'Venceu em {p.data_vencimento:%d/%m/%Y}' in html
        assert f'Vence em {p.data_vencimento:%d/%m/%Y}' not in html


# =============================================================================
# Extrato, APIs com parâmetro inválido e linha do tempo
# =============================================================================

class TestExtratoApisLinhaDoTempo:
    def test_extrato_em_ordem_pela_data_completa(self, cenario):
        ps = cenario['parcelas']
        HistoricoPagamentoFactory(parcela=ps[0], data_pagamento=date(2025, 12, 10))
        HistoricoPagamentoFactory(parcela=ps[1], data_pagamento=date(2026, 1, 5))
        from reportlab import platypus
        tabelas = []
        real = platypus.Table

        def captura(dados, *a, **k):
            tabelas.append(dados)
            return real(dados, *a, **k)

        with patch.object(platypus, 'Table', side_effect=captura):
            cenario['client'].get(
                reverse('portal_comprador:portal_timeline_pdf', args=[cenario['contrato'].pk]))
        datas = [linha[0] for linha in tabelas[0][1:]]
        assert datas == ['10/12/2025', '05/01/2026']

    @pytest.mark.parametrize('url,params', [
        ('portal_comprador:api_portal_vencimentos', {'data_inicio': '31/12/2026'}),
        ('portal_comprador:api_portal_vencimentos', {'data_fim': 'x'}),
        ('portal_comprador:api_portal_vencimentos', {'contrato': 'abc'}),
        ('portal_comprador:api_portal_vencimentos', {'page': 'abc'}),
        ('portal_comprador:api_portal_vencimentos', {'per_page': '0'}),
        ('portal_comprador:api_portal_boletos', {'contrato': '1.5'}),
        ('portal_comprador:api_portal_boletos', {'page': '-1'}),
        ('portal_comprador:api_portal_boletos', {'status_boleto': 'XYZ'}),
    ])
    def test_parametro_invalido_400(self, cenario, url, params):
        resp = cenario['client'].get(reverse(url), params)
        assert resp.status_code == 400
        assert resp.json()['sucesso'] is False

    def test_parametros_validos_200(self, cenario):
        c = cenario['client']
        assert c.get(reverse('portal_comprador:api_portal_vencimentos'),
                     {'data_inicio': '2020-01-01', 'contrato': cenario['contrato'].pk,
                      'page': 1, 'per_page': 10}).status_code == 200
        assert c.get(reverse('portal_comprador:api_portal_boletos'),
                     {'status_boleto': 'gerado'}).status_code == 200

    def test_linha_do_tempo_so_notificacoes_entregues(self, cenario):
        p = cenario['parcelas'][0]
        NotificacaoFactory(parcela=p, assunto='Aviso entregue', status=StatusNotificacao.ENVIADA,
                           data_envio=timezone.now())
        NotificacaoFactory(parcela=p, assunto='Aviso com erro', status=StatusNotificacao.ERRO)
        NotificacaoFactory(parcela=p, assunto='Aviso pendente', status=StatusNotificacao.PENDENTE)
        resp = cenario['client'].get(
            reverse('portal_comprador:portal_timeline', args=[cenario['contrato'].pk]))
        detalhes = [e['detalhe'] for e in resp.context['eventos']]
        assert 'Aviso entregue' in detalhes
        assert 'Aviso com erro' not in detalhes and 'Aviso pendente' not in detalhes

    def test_linha_do_tempo_nao_corta_as_mais_recentes(self, cenario, monkeypatch):
        monkeypatch.setattr(portal_views, 'LIMITE_NOTIFICACOES_TIMELINE', 3)
        p = cenario['parcelas'][0]
        agora = timezone.now()
        for i in range(5):
            NotificacaoFactory(parcela=p, assunto=f'Aviso {i}', status=StatusNotificacao.ENVIADA,
                               data_envio=agora - timedelta(days=10 - i))
        resp = cenario['client'].get(
            reverse('portal_comprador:portal_timeline', args=[cenario['contrato'].pk]))
        detalhes = [e['detalhe'] for e in resp.context['eventos'] if e['tipo'] == 'notificacao']
        assert sorted(detalhes) == ['Aviso 2', 'Aviso 3', 'Aviso 4']
