"""
Portal do Comprador — decisões de negócio D37, D38 e D39 (revisão do portal,
itens 5, 6 e 20).

- D37: intermediárias aparecem (com o rótulo "Intermediária") e entram no
  "para pagar hoje", no saldo, nos contadores e nos alertas, com as mesmas
  regras de pagamento da parcela mensal;
- D38: parcela em aberto sem boleto (vencida ou a vencer em até 30 dias) ganha
  "Gerar boleto atualizado", com o fluxo da 2ª via (POST, trava, tempos,
  auditoria) e os bloqueios (paga, contrato cancelado, reajuste, sem conta);
- D39: o simulador de antecipação está desativado (404).

Nenhum teste depende da hora do dia: as datas são relativas a
`timezone.localdate()`, a mesma data das telas.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from contratos.models import Contrato, PrestacaoIntermediaria, StatusContrato
from core.models import LogAuditoria
from financeiro.models import Parcela, StatusBoleto, TipoParcela
from financeiro.services.boleto_service import BoletoService
from financeiro.services.valor_atualizado import valor_atualizado_parcela
from portal_comprador import views as portal_views
from portal_comprador.models import AcessoComprador, LogAcessoComprador
from tests.fixtures.factories import (
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'
SEGUNDA_VIA = 'financeiro.services.boleto_service.BoletoService.gerar_segunda_via'
EMISSAO = 'financeiro.services.boleto_service.BoletoService.gerar_boleto'
PDF_EMISSAO = b'%PDF-1.4 emissao'
PDF_ATUALIZADO = b'%PDF-1.4 atualizado'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _hoje():
    return timezone.localdate()


def _emissao_ok(*args, **kwargs):
    return {
        'sucesso': True, 'nosso_numero': 'NN-PORTAL-1', 'nosso_numero_formatado': 'NN-PORTAL-1',
        'nosso_numero_dv': '', 'linha_digitavel': LINHA, 'codigo_barras': '3419' * 11,
        'valor': Decimal('1.00'), 'pdf_content': PDF_EMISSAO,
    }


def _logar(client, comprador):
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    client.force_login(acesso.usuario)
    return acesso


@pytest.fixture
def cenario(client):
    comprador = CompradorFactory()
    acesso = _logar(client, comprador)
    contrato = ContratoFactory(comprador=comprador, numero_contrato='CTR-DEC')
    ContaBancariaFactory(imobiliaria=contrato.imobiliaria)
    return {'client': client, 'comprador': comprador, 'acesso': acesso,
            'contrato': contrato, 'parcelas': list(contrato.parcelas.order_by('numero_parcela'))}


def _intermediaria(contrato, seq=1, valor='5000.00', dias=-60):
    """Intermediária vencida há `dias` (mês 1, com o 1º vencimento ajustado)."""
    Contrato.objects.filter(pk=contrato.pk).update(
        data_primeiro_vencimento=_hoje() + timedelta(days=dias))
    contrato.refresh_from_db()
    return PrestacaoIntermediaria.objects.create(
        contrato=contrato, numero_sequencial=seq, mes_vencimento=1, valor=Decimal(valor))


def _parcela_da(inter):
    inter.refresh_from_db()
    return inter.parcela_vinculada


def _sem_boleto(parcela, dias):
    parcela.data_vencimento = _hoje() + timedelta(days=dias)
    parcela.save()
    return parcela


def _url_gerar(pk):
    return reverse('portal_comprador:gerar_boleto_portal', args=[pk])


def _post_gerar(client, pk, **extra):
    return client.post(_url_gerar(pk), HTTP_ACCEPT='application/json', **extra)


# =============================================================================
# D37 — intermediárias: mostrar e somar
# =============================================================================

class TestIntermediariaNoPortal:
    def test_aparece_em_meus_boletos_com_rotulo(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        resp = cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        html = resp.content.decode()
        p = _parcela_da(inter)
        assert p is not None and p.tipo_parcela == TipoParcela.INTERMEDIARIA
        assert p.pk in [x.pk for x in resp.context['parcelas']]
        assert 'class="tag-intermediaria">Intermediária</span> 1' in html
        # não aparece como "Parcela 13 de 12"
        assert f'Parcela {p.numero_parcela} de' not in html

    def test_entra_nos_contadores_e_no_para_pagar_hoje(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        resp = cenario['client'].get(reverse('portal_comprador:dashboard'))
        p = _parcela_da(inter)
        va = valor_atualizado_parcela(p, _hoje())
        assert va.total > Decimal('5000.00')  # multa e juros do atraso (D32)
        assert resp.context['stats_parcelas']['vencidas'] == 1
        assert resp.context['vencido_atualizado'].total == va.total
        html = resp.content.decode()
        assert '1 parcela atrasada' in html
        assert resp.context['proxima_obrigacao'].pk == p.pk
        assert 'tag-intermediaria' in html

    def test_entra_no_saldo_e_nas_apis(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        client = cenario['client']
        normais = sum(x.valor_atual for x in cenario['parcelas'])
        resumo = client.get(reverse('portal_comprador:api_resumo_financeiro')).json()['resumo']
        assert Decimal(str(resumo['valor_pendente'])) == normais + Decimal('5000.00')
        assert resumo['vencidas'] == 1
        venc = client.get(reverse('portal_comprador:api_portal_vencimentos'),
                          {'status': 'vencido'}).json()
        assert venc['total'] == 1
        assert venc['parcelas'][0]['tipo_parcela'] == 'INTERMEDIARIA'
        assert venc['parcelas'][0]['id'] == _parcela_da(inter).pk

    def test_detalhe_do_contrato_mostra_e_conta(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        resp = cenario['client'].get(
            reverse('portal_comprador:detalhe_contrato', args=[cenario['contrato'].pk]))
        p = _parcela_da(inter)
        assert resp.context['stats_parcelas']['vencidas'] == 1
        assert resp.context['stats_parcelas']['pendentes'] == len(cenario['parcelas']) + 1
        assert resp.context['parcelas'][0].pk == p.pk  # pelo vencimento, a mais antiga
        assert resp.context['parcelas'][0].valor_atualizado is not None
        assert 'tag-intermediaria' in resp.content.decode()

    def test_uma_parcela_so_mesmo_com_varios_acessos(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        for nome in ('dashboard', 'meus_boletos', 'meus_contratos'):
            cenario['client'].get(reverse(f'portal_comprador:{nome}'))
        assert Parcela.objects.filter(contrato=cenario['contrato'],
                                      tipo_parcela=TipoParcela.INTERMEDIARIA).count() == 1
        assert _parcela_da(inter).valor_atual == Decimal('5000.00')

    def test_paga_entra_como_sempre_e_nao_ganha_outra_parcela(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        PrestacaoIntermediaria.objects.filter(pk=inter.pk).update(paga=True)
        cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert _parcela_da(inter) is None

    def test_contrato_cancelado_nao_entra(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        Contrato.objects.filter(pk=cenario['contrato'].pk).update(status=StatusContrato.CANCELADO)
        resp = cenario['client'].get(reverse('portal_comprador:dashboard'))
        assert _parcela_da(inter) is None
        assert resp.context['stats_parcelas']['vencidas'] == 0

    def test_cancelado_depois_bloqueia_pagamento(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        p = _parcela_da(inter)
        Parcela.objects.filter(pk=p.pk).update(
            nosso_numero='NN-I', status_boleto=StatusBoleto.GERADO, linha_digitavel=LINHA)
        Contrato.objects.filter(pk=cenario['contrato'].pk).update(status=StatusContrato.CANCELADO)
        client = cenario['client']
        with patch(SEGUNDA_VIA) as m:
            resp = client.post(reverse('portal_comprador:download_segunda_via', args=[p.pk]),
                               HTTP_ACCEPT='application/json')
        m.assert_not_called()
        assert resp.status_code == 400
        resp = client.get(reverse('portal_comprador:api_portal_linha_digitavel', args=[p.pk]))
        assert resp.status_code == 400
        resp = _post_gerar(client, p.pk)
        assert resp.status_code == 400
        html = client.get(reverse('portal_comprador:meus_boletos'), {'status': 'em_aberto'}).content.decode()
        assert LINHA not in html

    def test_com_boleto_tem_2a_via_linha_e_comprovante(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        client = cenario['client']
        client.get(reverse('portal_comprador:meus_boletos'))
        p = _parcela_da(inter)
        Parcela.objects.filter(pk=p.pk).update(
            nosso_numero='NN-I', status_boleto=StatusBoleto.GERADO, linha_digitavel=LINHA,
            boleto_pdf_db=b'%PDF-1.4 i')
        html = client.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-segunda-via="{p.pk}"' in html
        with patch(SEGUNDA_VIA, return_value={'sucesso': True, 'pdf_content': PDF_ATUALIZADO}):
            resp = client.post(reverse('portal_comprador:download_segunda_via', args=[p.pk]))
        assert resp['Content-Type'] == 'application/pdf'
        dados = client.get(reverse('portal_comprador:api_portal_linha_digitavel', args=[p.pk])).json()
        assert dados['linha_digitavel'] == LINHA
        assert dados['valor_atualizado'] == float(valor_atualizado_parcela(p, _hoje()).total)
        resp = client.get(reverse('portal_comprador:upload_comprovante', args=[p.pk]))
        assert resp.status_code == 200
        resp = client.post(reverse('portal_comprador:upload_comprovante', args=[p.pk]), {
            'valor_informado': '5100.00', 'data_pagamento_informada': _hoje().isoformat(),
            'forma_pagamento': 'PIX', 'comprovante': SimpleUploadedFile('c.pdf', b'%PDF-1.4')})
        assert resp.status_code == 302
        from portal_comprador.models import ComprovantePagamentoUpload
        assert ComprovantePagamentoUpload.objects.filter(parcela=p).exists()

    def test_de_outro_comprador_nao_e_tocada(self, cenario):
        outro = ContratoFactory(comprador=CompradorFactory(), imovel__imobiliaria=cenario['contrato'].imobiliaria)
        inter = _intermediaria(outro)
        cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        assert _parcela_da(inter) is None


# =============================================================================
# D38 — parcela sem boleto: gerar boleto no portal
# =============================================================================

class TestGerarBoletoNaTela:
    def test_vencida_sem_boleto_tem_botao_e_diz_venceu(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-gerar-boleto="{p.pk}"' in html
        assert 'Gerar boleto atualizado' in html
        assert 'Vencida, sem boleto' in html
        assert f'Vence em {p.data_vencimento:%d/%m/%Y}' not in html

    def test_a_vencer_em_30_dias_tem_botao(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], 10)
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-gerar-boleto="{p.pk}"' in html

    def test_distante_nao_tem_botao(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], 31 + 30)
        html = cenario['client'].get(reverse('portal_comprador:meus_boletos'),
                                     {'status': 'todos'}).content.decode()
        assert f'data-gerar-boleto="{p.pk}"' not in html

    def test_reajuste_pendente_mostra_aviso_e_contato_sem_botao(self, client):
        comprador = CompradorFactory()
        _logar(client, comprador)
        contrato = ContratoFactory(comprador=comprador, numero_parcelas=24,
                                   data_contrato=_hoje() - timedelta(days=400))
        ContaBancariaFactory(imobiliaria=contrato.imobiliaria)
        from notificacoes.models import ConfiguracaoWhatsApp
        ConfiguracaoWhatsApp.objects.create(nome='Atendimento', numero_remetente='whatsapp:+5531999990000')
        p = _sem_boleto(contrato.parcelas.get(numero_parcela=13), -5)
        html = client.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-gerar-boleto="{p.pk}"' not in html
        assert 'aguarda o reajuste anual' in html
        assert 'https://wa.me/5531999990000' in html
        assert contrato.imobiliaria.telefone in html
        with patch(EMISSAO) as m:
            resp = _post_gerar(client, p.pk)
        m.assert_not_called()
        assert resp.status_code == 400
        assert resp.json()['motivo'] == 'reajuste'
        assert 'wa.me' in resp.json()['erro']

    def test_sem_conta_bancaria_mensagem_amigavel(self, client):
        comprador = CompradorFactory()
        _logar(client, comprador)
        contrato = ContratoFactory(comprador=comprador)
        contrato.imobiliaria.contas_bancarias.all().delete()
        p = _sem_boleto(contrato.parcelas.order_by('numero_parcela').first(), -3)
        html = client.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert f'data-gerar-boleto="{p.pk}"' not in html
        assert 'ainda não configurou a conta bancária' in html
        with patch(EMISSAO) as m:
            resp = _post_gerar(client, p.pk)
        m.assert_not_called()
        assert resp.status_code == 400 and resp.json()['motivo'] == 'sem_conta'


class TestGerarBoletoFluxo:
    def test_get_responde_405(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        with patch(EMISSAO) as m:
            resp = cenario['client'].get(_url_gerar(p.pk))
        assert resp.status_code == 405
        m.assert_not_called()

    def test_post_sem_csrf_recusado(self, cenario):
        from django.test import Client
        p = _sem_boleto(cenario['parcelas'][0], -10)
        c = Client(enforce_csrf_checks=True)
        c.force_login(cenario['acesso'].usuario)
        with patch(EMISSAO) as m:
            resp = c.post(_url_gerar(p.pk))
        assert resp.status_code == 403
        m.assert_not_called()

    def test_vencida_emite_e_entrega_o_pdf_com_valor_de_hoje(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        visto = {}

        def emitir(servico, parcela, conta):
            visto.update(timeout=servico.timeout, tentativas=servico.max_tentativas,
                         acordar=servico.cold_start_wait)
            return _emissao_ok()

        def segunda(servico, parcela, conta, data_referencia=None):
            visto.update(sv_tentativas=servico.max_tentativas, sv_acordar=servico.cold_start_wait,
                         sv_timeout=servico.timeout, sv_data=data_referencia)
            return {'sucesso': True, 'pdf_content': PDF_ATUALIZADO}

        with patch.object(BoletoService, 'gerar_boleto', autospec=True, side_effect=emitir), \
                patch.object(BoletoService, 'gerar_segunda_via', autospec=True, side_effect=segunda):
            resp = cenario['client'].post(_url_gerar(p.pk))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert resp.content == PDF_ATUALIZADO
        assert 'segunda_via_' in resp['Content-Disposition']
        p.refresh_from_db()
        assert p.nosso_numero == 'NN-PORTAL-1' and p.status_boleto == StatusBoleto.GERADO
        # tempos do portal: as duas chamadas cabem no limite de 120 s do gunicorn
        # (o PDF logo depois da emissão usa um tempo menor: o serviço está acordado)
        pior = (visto['timeout'] * visto['tentativas'] + visto['acordar']
                + visto['sv_timeout'] * visto['sv_tentativas'] + visto['sv_acordar'])
        assert pior < 120
        assert visto['sv_data'] == _hoje()
        assert LogAuditoria.objects.filter(acao='BOLETO_GERADO', entidade='Parcela',
                                           entidade_pk=p.pk).exists()
        assert LogAcessoComprador.objects.filter(
            acesso_comprador=cenario['acesso'], pagina_acessada=f'gerar_boleto_{p.pk}').exists()
        assert cache.get(portal_views._chave_trava_segunda_via(p.pk)) is None

    def test_a_vencer_entrega_o_boleto_emitido(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], 10)
        with patch(EMISSAO, side_effect=_emissao_ok), patch(SEGUNDA_VIA) as sv:
            resp = cenario['client'].post(_url_gerar(p.pk))
        sv.assert_not_called()
        assert resp.content == PDF_EMISSAO
        assert 'boleto_' in resp['Content-Disposition']

    def test_intermediaria_sem_boleto_gera(self, cenario):
        inter = _intermediaria(cenario['contrato'])
        cenario['client'].get(reverse('portal_comprador:meus_boletos'))
        p = _parcela_da(inter)
        with patch(EMISSAO, side_effect=_emissao_ok), \
                patch(SEGUNDA_VIA, return_value={'sucesso': True, 'pdf_content': PDF_ATUALIZADO}):
            resp = cenario['client'].post(_url_gerar(p.pk))
        assert resp.content == PDF_ATUALIZADO
        p.refresh_from_db()
        assert p.tem_boleto
        cenario['contrato'].refresh_from_db()
        # o número interno da intermediária não mexe no último mês com boleto
        assert cenario['contrato'].ultimo_mes_boleto_gerado < p.numero_parcela

    def test_trava_ocupada_responde_aguarde(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        cache.add(portal_views._chave_trava_segunda_via(p.pk), 1, timeout=60)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 409
        assert 'já está sendo gerado' in resp.json()['erro']

    def test_pedido_durante_a_geracao_e_recusado(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], 10)
        client = cenario['client']
        respostas = []

        def emitir(*args, **kwargs):
            respostas.append(_post_gerar(client, p.pk))
            return _emissao_ok()

        with patch(EMISSAO, side_effect=emitir) as m:
            resp = client.post(_url_gerar(p.pk))
        assert resp.status_code == 200 and m.call_count == 1
        assert respostas[0].status_code == 409

    def test_falha_do_banco_mensagem_simples_e_trava_liberada(self, cenario, caplog):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        with patch(EMISSAO, return_value={'sucesso': False, 'erro': 'Timeout xyz'}):
            with caplog.at_level('WARNING', logger='portal_comprador.views'):
                resp = _post_gerar(cenario['client'], p.pk)
        assert resp.status_code == 503
        assert 'xyz' not in resp.json()['erro'] and 'Tente de novo' in resp.json()['erro']
        assert any('Timeout xyz' in r.getMessage() for r in caplog.records)
        assert cache.get(portal_views._chave_trava_segunda_via(p.pk)) is None
        p.refresh_from_db()
        assert not p.tem_boleto

    def test_pdf_atualizado_falha_depois_de_emitir(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        with patch(EMISSAO, side_effect=_emissao_ok), \
                patch(SEGUNDA_VIA, return_value={'sucesso': False, 'erro': 'x'}):
            resp = _post_gerar(cenario['client'], p.pk)
        assert resp.status_code == 503
        assert resp.json()['gerado'] is True
        p.refresh_from_db()
        assert p.tem_boleto

    def test_sem_js_volta_para_meus_boletos(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        with patch(EMISSAO, return_value={'sucesso': False}):
            resp = cenario['client'].post(_url_gerar(p.pk), {'status': 'vencidos', 'page': '2'})
        assert resp.status_code == 302
        assert 'status=vencidos' in resp.url and 'page=2' in resp.url


class TestGerarBoletoRecusado:
    def test_parcela_paga(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        Parcela.objects.filter(pk=p.pk).update(pago=True, data_pagamento=_hoje())
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 400 and 'já está paga' in resp.json()['erro']

    def test_contrato_cancelado(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        Contrato.objects.filter(pk=cenario['contrato'].pk).update(status=StatusContrato.CANCELADO)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 400 and 'encerrado' in resp.json()['erro']

    def test_ja_tem_boleto(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        Parcela.objects.filter(pk=p.pk).update(nosso_numero='NN1', status_boleto=StatusBoleto.GERADO)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 409 and resp.json()['motivo'] == 'tem_boleto'

    @pytest.mark.parametrize('status', [StatusBoleto.CANCELADO, StatusBoleto.PROTESTADO])
    def test_boleto_cancelado_ou_protestado(self, cenario, status):
        p = _sem_boleto(cenario['parcelas'][0], -10)
        Parcela.objects.filter(pk=p.pk).update(status_boleto=status)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 400

    def test_distante_recusada(self, cenario):
        p = _sem_boleto(cenario['parcelas'][0], 60)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 400 and resp.json()['motivo'] == 'fora_da_janela'

    def test_de_outro_comprador_404(self, cenario):
        outro = ContratoFactory(comprador=CompradorFactory())
        p = _sem_boleto(outro.parcelas.order_by('numero_parcela').first(), -10)
        with patch(EMISSAO) as m:
            resp = _post_gerar(cenario['client'], p.pk)
        m.assert_not_called()
        assert resp.status_code == 404


# =============================================================================
# D39 — simulador de antecipação desativado
# =============================================================================

class TestSimuladorDesativado:
    def test_rota_responde_404(self, cenario):
        url = reverse('portal_comprador:simulador_antecipacao', args=[cenario['contrato'].pk])
        assert cenario['client'].get(url).status_code == 404
        assert cenario['client'].post(url, {'desconto': '100'}).status_code == 404
