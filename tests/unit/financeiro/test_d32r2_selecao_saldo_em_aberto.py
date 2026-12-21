"""
D32 (revisão 2) — valores vencidos: a parcela é a referência da obrigação.

Tabela da decisão (compõe o saldo em aberto?):
- contrato ativo e parcela vencida ............................ sim
- contrato cancelado (o modelo não tem saldo residual exigível)  não
- parcela cancelada ........ não existe no modelo (StatusBoleto é do boleto)
- parcela paga ............................................... não
- boleto cancelado e parcela em aberto ........................ sim
- boleto ainda não emitido e parcela em aberto ................ sim
- boleto substituído .......................... sim, a parcela uma única vez

E a mesma seleção + o mesmo cálculo (principal, multa, juros, total) em:
painel, listagem, portal, contratos com maior atraso, relatório de Prestações
a Pagar, 2ª via (tela e JSON) e WhatsApp — todos com a data local de hoje.
"""
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from contratos.models import StatusContrato
from core.hashids_utils import encode_id
from financeiro.models import Parcela, StatusBoleto
from financeiro.services.relatorio_service import (
    FiltroRelatorio, RelatorioService, StatusParcela,
)
from financeiro.services.valor_atualizado import (
    compoe_saldo_em_aberto,
    contratos_com_maior_atraso,
    parcelas_em_aberto,
    parcelas_vencidas_em_aberto,
    valor_atualizado,
    valor_atualizado_parcela,
)
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ArquivoRemessaFactory,
    CompradorFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ImovelFactory,
    ItemRemessaFactory,
    ParcelaFactory,
    UserFactory,
)


def _contrato(**kw):
    contrato = ContratoFactory(percentual_multa=Decimal('2.00'),
                               percentual_juros_mora=Decimal('1.00'), **kw)
    contrato.parcelas.all().delete()
    return contrato


def _parcela(contrato, n, venc, valor, **kw):
    return ParcelaFactory(contrato=contrato, numero_parcela=n, data_vencimento=venc,
                          valor_original=Decimal(valor), valor_atual=Decimal(valor), **kw)


@pytest.fixture
def cenario(db):
    """
    Um comprador, um contrato ativo e um cancelado na imobiliária do operador.

    Contrato ativo:
      1 vencida, boleto registrado ................ entra
      2 vencida, boleto cancelado ................. entra
      3 vencida, boleto não emitido ............... entra
      4 vencida, boleto substituído (reemitido,
        duas remessas para a mesma parcela) ....... entra uma vez
      5 vencida e paga ............................ não entra
      6 a vencer .................................. só no saldo, não nas vencidas
    Contrato cancelado:
      1 vencida, boleto registrado ................ não entra
    """
    cache.clear()
    operador = UserFactory(is_staff=False, is_superuser=False)
    imob = AcessoUsuarioFactory(usuario=operador).imobiliaria
    comprador = CompradorFactory()
    hoje = timezone.localdate()
    ativo = _contrato(imovel=ImovelFactory(imobiliaria=imob), comprador=comprador)
    cancelado = _contrato(imovel=ImovelFactory(imobiliaria=imob), comprador=comprador,
                          status=StatusContrato.CANCELADO)

    p = {}
    p['registrado'] = _parcela(ativo, 1, hoje - timedelta(days=45), '100000.00',
                               nosso_numero='NN1', status_boleto=StatusBoleto.REGISTRADO)
    p['boleto_cancelado'] = _parcela(ativo, 2, hoje - timedelta(days=7), '333.33',
                                     nosso_numero='NN2', status_boleto=StatusBoleto.CANCELADO)
    p['nao_emitido'] = _parcela(ativo, 3, hoje - timedelta(days=20), '250.00',
                                status_boleto=StatusBoleto.NAO_GERADO)
    p['substituido'] = _parcela(ativo, 4, hoje - timedelta(days=3), '1234.57',
                                nosso_numero='NN4-NOVO', status_boleto=StatusBoleto.REGISTRADO)
    conta = ContaBancariaFactory(imobiliaria=imob)
    for nn in ('NN4-ANTIGO', 'NN4-NOVO'):  # boleto antigo e o que o substituiu
        ItemRemessaFactory(parcela=p['substituido'], nosso_numero=nn,
                           arquivo_remessa=ArquivoRemessaFactory(conta_bancaria=conta))
    p['paga'] = _parcela(ativo, 5, hoje - timedelta(days=60), '900.00', pago=True,
                         valor_pago=Decimal('900.00'), data_pagamento=hoje - timedelta(days=59),
                         status_boleto=StatusBoleto.PAGO, nosso_numero='NN5')
    p['a_vencer'] = _parcela(ativo, 6, hoje + timedelta(days=10), '500.00',
                             nosso_numero='NN6', status_boleto=StatusBoleto.REGISTRADO)
    p['contrato_cancelado'] = _parcela(cancelado, 1, hoje - timedelta(days=30), '777.00',
                                       nosso_numero='NN7', status_boleto=StatusBoleto.REGISTRADO)
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    vencidas = [p['registrado'], p['boleto_cancelado'], p['nao_emitido'], p['substituido']]
    yield {'operador': operador, 'imob': imob, 'acesso': acesso, 'hoje': hoje,
           'p': p, 'ativo': ativo, 'cancelado': cancelado, 'vencidas': vencidas,
           'esperado': valor_atualizado(vencidas, hoje), 'comprador': comprador}
    cache.clear()


# ── Tabela da decisão, linha a linha ─────────────────────────────────────────

LINHAS = [
    ('registrado', True),          # contrato ativo e parcela vencida
    ('contrato_cancelado', False),  # contrato cancelado, sem saldo residual
    ('paga', False),               # parcela paga
    ('boleto_cancelado', True),    # boleto cancelado e parcela em aberto
    ('nao_emitido', True),         # boleto ainda não emitido
    ('substituido', True),         # boleto substituído
]


@pytest.mark.django_db
class TestTabelaDaDecisao:

    @pytest.mark.parametrize('chave,entra', LINHAS)
    def test_linha(self, cenario, chave, entra):
        parcela = cenario['p'][chave]
        vencidas = parcelas_vencidas_em_aberto(Parcela.objects.all(), cenario['hoje'])
        assert vencidas.filter(pk=parcela.pk).exists() is entra
        assert parcelas_em_aberto(Parcela.objects.all()).filter(pk=parcela.pk).exists() is entra
        assert compoe_saldo_em_aberto(parcela) is entra

    def test_a_vencer_compoe_o_saldo_mas_nao_as_vencidas(self, cenario):
        p = cenario['p']['a_vencer']
        assert parcelas_em_aberto(Parcela.objects.all()).filter(pk=p.pk).exists()
        assert not parcelas_vencidas_em_aberto(
            Parcela.objects.all(), cenario['hoje']).filter(pk=p.pk).exists()

    def test_vence_hoje_ainda_nao_esta_vencida(self, cenario):
        p = _parcela(cenario['ativo'], 9, cenario['hoje'], '10.00')
        assert not parcelas_vencidas_em_aberto(
            Parcela.objects.all(), cenario['hoje']).filter(pk=p.pk).exists()

    def test_estado_do_boleto_nao_exclui_a_parcela(self, cenario):
        """Nenhum StatusBoleto tira uma parcela não paga da seleção."""
        p = cenario['p']['registrado']
        for status in StatusBoleto.values:
            if status == StatusBoleto.PAGO:
                continue
            Parcela.objects.filter(pk=p.pk).update(status_boleto=status)
            assert parcelas_vencidas_em_aberto(
                Parcela.objects.all(), cenario['hoje']).filter(pk=p.pk).exists(), status

    def test_contrato_suspenso_continua_no_saldo(self, cenario):
        """Só o contrato cancelado sai: suspenso não é cancelado."""
        cenario['ativo'].__class__.objects.filter(pk=cenario['ativo'].pk).update(
            status=StatusContrato.SUSPENSO)
        qs = parcelas_vencidas_em_aberto(Parcela.objects.all(), cenario['hoje'])
        assert qs.filter(pk=cenario['p']['registrado'].pk).exists()

    def test_conjunto_selecionado(self, cenario):
        qs = parcelas_vencidas_em_aberto(Parcela.objects.all(), cenario['hoje'])
        assert set(qs.values_list('pk', flat=True)) == {p.pk for p in cenario['vencidas']}


@pytest.mark.django_db
class TestBoletoSubstituidoUmaVez:

    def test_juncao_com_remessas_nao_duplica_no_maior_atraso(self, cenario):
        """Mesmo que a consulta de origem passe pelas remessas (2 linhas para a
        parcela 4), a parcela conta uma vez."""
        hoje = cenario['hoje']
        com_juncao = Parcela.objects.filter(
            contrato=cenario['ativo'], itens_remessa__isnull=False) | Parcela.objects.filter(
            contrato=cenario['ativo'])
        res = contratos_com_maior_atraso(com_juncao, hoje)
        assert len(res) == 1
        assert res[0]['parcelas_atraso'] == 4
        assert res[0]['composicao'] == cenario['esperado']

    def test_painel_e_lista_contam_a_parcela_uma_vez(self, client, cenario):
        client.force_login(cenario['operador'])
        painel = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        assert painel.context['parcelas_vencidas'] == 4
        assert painel.context['vencido_atualizado'].quantidade == 4
        lista = client.get(reverse('financeiro:listar_parcelas'), {'status': 'vencidas'})
        assert lista.context['vencidas_atualizado'].quantidade == 4
        assert lista.context['total_parcelas'] == 4


# ── Mesmos números em todas as telas ─────────────────────────────────────────

def _total_brl(texto):
    return Decimal(texto.replace('.', '').replace(',', '.'))


@pytest.mark.django_db
class TestMesmosNumeros:

    def test_esperado(self, cenario):
        e = cenario['esperado']
        assert e.quantidade == 4
        assert e.principal == Decimal('101817.90')
        assert e.total == e.principal + e.multa + e.juros

    def test_painel(self, client, cenario):
        client.force_login(cenario['operador'])
        resp = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        ind = {i['chave']: i for i in resp.context['indicadores']}
        assert ind['vencido_carteira']['composicao'] == cenario['esperado']
        assert ind['vencido_carteira']['valor'] == cenario['esperado'].total
        # Em aberto (carteira): vencidas + a vencer, sem o contrato cancelado
        assert resp.context['parcelas_pendentes'] == 5
        assert ind['saldo_carteira']['valor'] == (
            cenario['esperado'].principal + Decimal('500.00'))
        assert 'contratos não cancelados' in ind['vencido_carteira']['formula']

    def test_lista(self, client, cenario):
        client.force_login(cenario['operador'])
        resp = client.get(reverse('financeiro:listar_parcelas'), {'status': 'vencidas'})
        assert resp.context['vencidas_atualizado'] == cenario['esperado']
        linhas = [p for p in resp.context['parcelas'] if p.valor_atualizado]
        assert sum(p.valor_atualizado.total for p in linhas) == cenario['esperado'].total
        pend = client.get(reverse('financeiro:listar_parcelas'), {'status': 'pendentes'})
        assert pend.context['total_parcelas'] == 5

    def test_maior_atraso(self, client, cenario):
        client.force_login(cenario['operador'])
        resp = client.get(reverse('financeiro:dashboard'), {'imobiliaria': cenario['imob'].pk})
        itens = resp.context['contratos_mais_atraso']
        assert [i['contrato'].pk for i in itens] == [cenario['ativo'].pk]
        item = itens[0]
        assert item['valor_atraso'] == cenario['esperado'].total
        assert item['composicao'] == cenario['esperado']
        assert item['parcelas_atraso'] == 4
        assert item['dias_atraso'] == 45
        html = resp.content.decode()
        assert 'Total atualizado em' in html
        assert 'Principal R$' in html

    def test_maior_atraso_ordena_pelo_total_atualizado(self, cenario):
        """Mesmo principal, mais dias de atraso → total maior → vem primeiro."""
        hoje = cenario['hoje']
        a = _contrato(imovel=ImovelFactory(imobiliaria=cenario['imob']))
        b = _contrato(imovel=ImovelFactory(imobiliaria=cenario['imob']))
        _parcela(a, 1, hoje - timedelta(days=5), '1000.00')
        _parcela(b, 1, hoje - timedelta(days=90), '1000.00')
        res = contratos_com_maior_atraso(
            Parcela.objects.filter(contrato__in=[a, b]), hoje)
        assert [r['contrato'].pk for r in res] == [b.pk, a.pk]
        assert res[0]['valor_atraso'] > res[1]['valor_atraso']

    def test_portal(self, client, cenario):
        client.force_login(cenario['acesso'].usuario)
        resp = client.get(reverse('portal_comprador:meus_boletos'), {'status': 'vencidos'})
        parcelas = list(resp.context['parcelas'])
        assert {p.pk for p in parcelas} == {p.pk for p in cenario['vencidas']}
        # inclusive boleto cancelado e não emitido mostram o valor de hoje
        assert all(p.valor_atualizado for p in parcelas)
        assert sum(p.valor_atualizado.total for p in parcelas) == cenario['esperado'].total

        inicio = client.get(reverse('portal_comprador:dashboard'))
        assert inicio.context['vencido_atualizado'] == cenario['esperado']
        assert inicio.context['stats_parcelas']['vencidas'] == 4
        assert 'para pagar hoje' in inicio.content.decode()

        resumo = client.get(reverse('portal_comprador:api_resumo_financeiro')).json()['resumo']
        assert resumo['vencidas'] == 4
        assert Decimal(str(resumo['vencido_atualizado'])) == cenario['esperado'].total

        venc = client.get(reverse('portal_comprador:api_portal_vencimentos'),
                          {'status': 'vencido'}).json()
        assert venc['totais']['quantidade_vencidas'] == 4
        assert sum(Decimal(str(i['valor_atualizado'])) for i in venc['parcelas']) == \
            cenario['esperado'].total

    def test_prestacoes_a_pagar(self, cenario):
        filtro = FiltroRelatorio(imobiliaria_ids=[cenario['imob'].pk],
                                 status=StatusParcela.VENCIDAS)
        rel = RelatorioService().gerar_relatorio_prestacoes_a_pagar(filtro)
        tot = rel['totalizador']
        e = cenario['esperado']
        assert tot.parcelas_vencidas == 4
        assert (tot.valor_principal, tot.valor_multa, tot.valor_juros, tot.valor_total) == (
            e.principal, e.multa, e.juros, e.total)
        assert tot.valor_vencido == e.total
        assert rel['data_referencia'] == cenario['hoje']

    def test_prestacoes_a_pagar_ignora_desconto_residual(self, cenario):
        """Desconto gravado numa parcela não paga (estorno) não muda o total."""
        Parcela.objects.filter(pk=cenario['p']['registrado'].pk).update(
            valor_desconto=Decimal('50.00'))
        filtro = FiltroRelatorio(imobiliaria_ids=[cenario['imob'].pk],
                                 status=StatusParcela.VENCIDAS)
        tot = RelatorioService().gerar_relatorio_prestacoes_a_pagar(filtro)['totalizador']
        assert tot.valor_total == cenario['esperado'].total

    def test_segunda_via_tela_e_pdf(self, client, cenario):
        client.force_login(cenario['operador'])
        soma = Decimal('0.00')
        for p in cenario['vencidas']:
            resp = client.get(reverse('financeiro:segunda_via_boleto',
                                      kwargs={'hid': encode_id(p.pk)}))
            assert resp.status_code == 200
            va = valor_atualizado_parcela(p, cenario['hoje'])
            assert (resp.context['valor_juros'], resp.context['valor_multa'],
                    resp.context['valor_total']) == (va.juros, va.multa, va.total)
            soma += resp.context['valor_total']
        assert soma == cenario['esperado'].total

    def test_segunda_via_servico_pdf_usa_o_mesmo_valor(self, cenario):
        from financeiro.services.boleto_service import BoletoService
        p = cenario['p']['registrado']
        svc = BoletoService()
        capturado = {}

        def _api(banco, dados):
            capturado.update(dados)
            return {'sucesso': True, 'pdf_content': b'%PDF'}

        with mock.patch.object(Parcela, 'get_nosso_numero_sequencial', return_value='1'), \
             mock.patch.object(svc, '_montar_dados_boleto', return_value=({'instrucao1': ''}, None)), \
             mock.patch.object(svc, '_get_banco_brcobranca', return_value='itau'), \
             mock.patch.object(svc, '_chamar_api_boleto', side_effect=_api):
            res = svc.gerar_segunda_via(p, object(), data_referencia=cenario['hoje'])
        va = valor_atualizado_parcela(p, cenario['hoje'])
        assert res['valor_total'] == va.total
        assert Decimal(str(capturado['valor'])) == va.total

    def test_segunda_via_servico_recusa_parcela_paga(self, cenario):
        from financeiro.services.boleto_service import BoletoService
        res = BoletoService().gerar_segunda_via(cenario['p']['paga'], object(),
                                                data_referencia=cenario['hoje'])
        assert res['sucesso'] is False

    def test_segunda_via_json_do_portal(self, client, cenario):
        client.force_login(cenario['acesso'].usuario)
        for p in (cenario['p']['registrado'], cenario['p']['substituido']):
            with mock.patch('portal_comprador.views._conta_da_segunda_via', return_value=object()):
                dados = client.post(reverse('portal_comprador:api_portal_segunda_via',
                                            args=[p.pk])).json()
            va = valor_atualizado_parcela(p, cenario['hoje'])
            assert Decimal(str(dados['valor_total'])) == va.total

    def test_tela_do_boleto_e_link_publico(self, cenario):
        """`calcular_valores_hoje` (tela do boleto e link público) = mesmo total."""
        for p in cenario['vencidas']:
            v = p.calcular_valores_hoje()
            va = valor_atualizado_parcela(p, cenario['hoje'])
            assert (v['multa_hoje'], v['juros_hoje'], v['valor_total_hoje']) == (
                va.multa, va.juros, va.total)

    def test_whatsapp(self, cenario):
        from notificacoes.whatsapp_bot import WhatsAppBotService
        bot = WhatsAppBotService()
        respostas = []
        sessao = mock.MagicMock(comprador=cenario['comprador'], numero_whatsapp='5531999990001')
        with mock.patch.object(WhatsAppBotService, '_responder',
                               side_effect=lambda tel, txt, cfg: respostas.append(txt)), \
             mock.patch.object(WhatsAppBotService, '_exigir_contrato', return_value=None), \
             mock.patch.object(WhatsAppBotService, '_set_estado'):
            assert {p.pk for p in bot._parcelas_abertas(cenario['comprador'], vencidas_only=True)} \
                == {p.pk for p in cenario['vencidas']}
            bot._iniciar_atraso(sessao, mock.MagicMock())
        totais = [_total_brl(t) for t in re.findall(r'Total hoje: R\$ ([\d.,]+)', respostas[-1])]
        assert len(totais) == 4
        assert sum(totais) == cenario['esperado'].total
        assert 'NN7' not in respostas[-1]

    def test_whatsapp_segunda_via_informa_o_mesmo_valor(self, cenario):
        from notificacoes.whatsapp_bot import WhatsAppBotService
        p = cenario['p']['substituido']
        respostas = []
        sessao = mock.MagicMock(comprador=cenario['comprador'], numero_whatsapp='5531999990001')
        with mock.patch.object(WhatsAppBotService, '_responder',
                               side_effect=lambda tel, txt, cfg: respostas.append(txt)), \
             mock.patch('contratos.models.Contrato.get_conta_bancaria', return_value=object()), \
             mock.patch('financeiro.services.boleto_service.BoletoService.gerar_segunda_via',
                        return_value={'sucesso': True, 'valor_total': Decimal('1')}):
            WhatsAppBotService()._enviar_2a_via_parcela(sessao, p.pk, mock.MagicMock())
        valor = _total_brl(re.search(r'Valor: R\$ ([\d.,]+)', respostas[-1]).group(1))
        assert valor == valor_atualizado_parcela(p, cenario['hoje']).total

    def test_whatsapp_recusa_segunda_via_de_boleto_cancelado(self, cenario):
        """Mesma regra do portal: boleto cancelado não ganha 2ª via pelo WhatsApp."""
        from notificacoes.whatsapp_bot import WhatsAppBotService
        p = cenario['p']['boleto_cancelado']
        respostas = []
        sessao = mock.MagicMock(comprador=cenario['comprador'], numero_whatsapp='5531999990001')
        with mock.patch.object(WhatsAppBotService, '_responder',
                               side_effect=lambda tel, txt, cfg: respostas.append(txt)), \
             mock.patch('financeiro.services.boleto_service.BoletoService.gerar_segunda_via') as gerar:
            WhatsAppBotService()._enviar_2a_via_parcela(sessao, p.pk, mock.MagicMock())
        gerar.assert_not_called()
        assert 'não pode ser pago' in respostas[-1]


# ── Data de referência ──────────────────────────────────────────────────────

@pytest.mark.django_db
class TestDataDeReferencia:

    def test_relatorio_usa_a_data_local_e_nao_a_do_servidor(self, cenario):
        """Com a data local à frente da do servidor, a parcela 'a vencer' do
        servidor já está vencida no relatório — e com os encargos dessa data."""
        ref = date.today() + timedelta(days=40)
        p = cenario['p']['a_vencer']
        filtro = FiltroRelatorio(imobiliaria_ids=[cenario['imob'].pk],
                                 status=StatusParcela.VENCIDAS)
        with mock.patch('django.utils.timezone.localdate', return_value=ref):
            rel = RelatorioService().gerar_relatorio_prestacoes_a_pagar(filtro)
        assert rel['data_referencia'] == ref
        item = next(i for i in rel['itens'] if i.numero_parcela == p.numero_parcela
                    and i.contrato_numero == cenario['ativo'].numero_contrato)
        va = valor_atualizado_parcela(p, ref)
        assert (item.valor_multa, item.valor_juros, item.valor_total) == (
            va.multa, va.juros, va.total)
        assert item.dias_atraso == (ref - p.data_vencimento).days

    def test_valores_hoje_usa_a_data_local(self, cenario):
        ref = date.today() + timedelta(days=40)
        p = cenario['p']['a_vencer']
        with mock.patch('django.utils.timezone.localdate', return_value=ref):
            v = p.calcular_valores_hoje()
        assert v['vencido'] is True
        assert v['valor_total_hoje'] == valor_atualizado_parcela(p, ref).total

    def test_selecao_exige_data(self):
        from financeiro.services.valor_atualizado import q_vencidas_em_aberto
        with pytest.raises(ValueError):
            q_vencidas_em_aberto(None)
