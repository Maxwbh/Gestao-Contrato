"""
Decisões D06–D09 (HU-24, HU-25, HU-26) — competência e carteira.

  - D06: competência ausente → atual; inválida → erro claro (400 na API,
    mensagem na tela), nunca "sem filtro"; quantidade 1 → só a competência;
    quantidade > 1 → avança a partir dela.
  - D07: intermediária entra pela competência do vencimento EFETIVO; é
    adicional às normais, dentro do intervalo coberto e da opção de inclusão.
  - D08: uma única seleção por competência (passo 1 do hub, prévia, geração,
    "gerar e preparar remessa", contadores e indicadores), propagada entre telas.
  - D09: carteira a vencer inclui parcelas futuras sem boleto; indicadores
    separados (carteira a vencer, boletos a vencer, aguardando geração,
    vencidas, recebido).

Bugs da conferência corrigidos junto (HU-23/25/26): hub ignorava a competência
no passo 1 e no botão encadeado; aviso "Remessa concluída" com remessa não
enviada e ignorando filtros; contador da faixa de atraso maior que as linhas.
"""
import calendar
import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from tests.fixtures.factories import (
    ArquivoRemessaFactory,
    ContaBancariaFactory,
    ContratoFactory,
    HistoricoPagamentoFactory,
    ImobiliariaFactory,
    ImovelFactory,
    ItemRemessaFactory,
    ParcelaFactory,
)

User = get_user_model()

LOTE = 'financeiro.services.boleto_service.BoletoService.gerar_boletos_lote'
NOTIFICAR = 'financeiro.services.geracao_boletos_service.GeracaoBoletosService.notificar_lote'


def _lote_ok(pares, *a, **kw):
    from financeiro.models import StatusBoleto
    for parcela, _conta in pares:
        parcela.status_boleto = StatusBoleto.GERADO
        parcela.nosso_numero = f'NN{parcela.pk}'
        parcela.save(update_fields=['status_boleto', 'nosso_numero'])
    return {'gerados': len(pares), 'erros': []}


def _fim_mes(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _mes_seguinte(d):
    return _fim_mes(d) + timedelta(days=1)


@pytest.fixture
def staff(db):
    u = User.objects.create_user('comp_staff', password='x', is_staff=True, is_superuser=True)
    c = Client()
    c.force_login(u)
    return c


@pytest.fixture
def contrato_fixo(db):
    """Contrato FIXO (sem bloqueio por reajuste), sem parcelas automáticas."""
    from contratos.models import TipoCorrecao
    c = ContratoFactory(tipo_correcao=TipoCorrecao.FIXO)
    c.parcelas.all().delete()
    conta = ContaBancariaFactory(imobiliaria=c.imobiliaria, principal=True,
                                 cobranca_registrada=True)
    return c, conta


def _parcela(contrato, vencimento, status=None, **extra):
    from financeiro.models import StatusBoleto
    dados = dict(contrato=contrato, data_vencimento=vencimento,
                 status_boleto=status or StatusBoleto.NAO_GERADO,
                 valor_original=Decimal('1000.00'), valor_atual=Decimal('1000.00'))
    dados.update(extra)
    return ParcelaFactory(**dados)


# =============================================================================
# D06 — competência
# =============================================================================

class TestD06RegraCompetencia:
    """Uma linha por situação da tabela da D06."""

    def test_mes_e_ano_ausentes_usam_competencia_atual(self):
        from financeiro.services.geracao_boletos_service import (
            janela_competencia, resolver_competencia,
        )
        hoje = date(2026, 12, 13)
        assert resolver_competencia(None, None, hoje=hoje) == (12, 2026)
        assert resolver_competencia('', '  ', hoje=hoje) == (12, 2026)
        inicio, fim, fim_mes = janela_competencia(None, None, 1, hoje=hoje)
        assert (inicio, fim, fim_mes) == (date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 31))

    def test_mes_e_ano_informados_usam_competencia_selecionada(self):
        from financeiro.services.geracao_boletos_service import resolver_competencia
        assert resolver_competencia('6', '2025') == (6, 2025)
        assert resolver_competencia(2, 2027) == (2, 2027)

    @pytest.mark.parametrize('mes,ano', [
        ('13', '2026'), ('0', '2026'), ('abc', '2026'), ('6', 'x'),
        ('6', ''), ('', '2026'), ('6', '99999'),
    ])
    def test_mes_ou_ano_invalido_apresenta_erro(self, mes, ano):
        from financeiro.services.geracao_boletos_service import (
            CompetenciaInvalida, janela_competencia,
        )
        with pytest.raises(CompetenciaInvalida):
            janela_competencia(mes, ano, 1)

    def test_quantidade_1_somente_competencia(self):
        from financeiro.services.geracao_boletos_service import janela_competencia
        assert janela_competencia(2, 2026, 1) == (date(2026, 2, 1), date(2026, 2, 28), date(2026, 2, 28))

    def test_quantidade_maior_que_1_avanca_a_partir_da_competencia(self):
        from financeiro.services.geracao_boletos_service import janela_competencia
        inicio, fim, fim_mes = janela_competencia(2, 2026, 3)
        assert inicio == date(2026, 2, 1) and fim is None and fim_mes == date(2026, 2, 28)


@pytest.mark.django_db
class TestD06NasTelasENaApi:
    def _contrato_com_meses(self, contrato, primeiro, n):
        d = primeiro
        for _ in range(n):
            _parcela(contrato, d)
            d = _mes_seguinte(d).replace(day=10)

    def test_quantidade_1_gera_so_a_competencia(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        self._contrato_com_meses(contrato, date(2027, 3, 10), 3)
        with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'contratos', 'contrato_ids': [contrato.pk], 'quantidade': 1,
                'mes': 4, 'ano': 2027, 'incluir_intermediarias': False,
            }), content_type='application/json')
        assert r.json()['total_gerados'] == 1
        from financeiro.models import StatusBoleto
        assert list(contrato.parcelas.filter(status_boleto=StatusBoleto.GERADO)
                    .values_list('data_vencimento', flat=True)) == [date(2027, 4, 10)]

    def test_quantidade_maior_avanca_a_partir_da_competencia(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        self._contrato_com_meses(contrato, date(2027, 3, 10), 4)
        with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'contratos', 'contrato_ids': [contrato.pk], 'quantidade': 2,
                'mes': 4, 'ano': 2027, 'incluir_intermediarias': False,
            }), content_type='application/json')
        assert r.json()['total_gerados'] == 2
        from financeiro.models import StatusBoleto
        assert sorted(contrato.parcelas.filter(status_boleto=StatusBoleto.GERADO)
                      .values_list('data_vencimento', flat=True)) == [date(2027, 4, 10), date(2027, 5, 10)]

    def test_gerar_sem_competencia_usa_a_atual(self, contrato_fixo, staff):
        """Antes: sem mês/ano gerava as próximas pendentes de qualquer mês."""
        contrato, _ = contrato_fixo
        hoje = timezone.localdate()
        atual = _parcela(contrato, _fim_mes(hoje))
        _parcela(contrato, _mes_seguinte(hoje).replace(day=10))
        with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'contratos', 'contrato_ids': [contrato.pk], 'quantidade': 1,
                'incluir_intermediarias': False,
            }), content_type='application/json')
        assert r.json()['total_gerados'] == 1
        atual.refresh_from_db()
        assert atual.status_boleto == 'GERADO'

    def test_api_gerar_competencia_invalida_400(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        _parcela(contrato, timezone.localdate())
        with patch(LOTE, side_effect=_lote_ok) as lote:
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'todos', 'quantidade': 1, 'mes': 13, 'ano': 2026,
            }), content_type='application/json')
        assert r.status_code == 400
        assert r.json()['sucesso'] is False and 'Mês inválido' in r.json()['erro']
        lote.assert_not_called()

    @pytest.mark.parametrize('rota', [
        'financeiro:api_cobranca_estado', 'financeiro:api_conciliacao_saude',
    ])
    def test_apis_competencia_invalida_400(self, staff, rota):
        r = staff.get(reverse(rota), {'mes': 'abc', 'ano': 2026})
        assert r.status_code == 400
        assert r.json()['sucesso'] is False and r.json()['erro']

    @pytest.mark.parametrize('rota', [
        'financeiro:boletos_painel', 'financeiro:cobranca_hub',
        'financeiro:painel_conciliacao_saude', 'financeiro:remessa_painel',
    ])
    def test_telas_competencia_invalida_mostram_erro(self, contrato_fixo, staff, rota):
        contrato, _ = contrato_fixo
        _parcela(contrato, timezone.localdate())
        r = staff.get(reverse(rota), {'mes': 13, 'ano': 2026})
        assert r.status_code == 200
        html = r.content.decode()
        assert 'Competência inválida.' in html and 'Mês inválido' in html
        assert r.context['competencia_erro']

    def test_painel_sem_competencia_mostra_a_atual(self, staff):
        r = staff.get(reverse('financeiro:boletos_painel'))
        hoje = timezone.localdate()
        assert (r.context['filtro_mes'], r.context['filtro_ano']) == (hoje.month, hoje.year)
        assert not r.context['competencia_erro']


# =============================================================================
# D07 — intermediárias pelo vencimento efetivo (exemplo dez/2026)
# =============================================================================

@pytest.fixture
def contrato_dez26(db):
    """
    Exemplo da D07: competência dez/2026, quantidade 1.
      Normal        10/12/2026 → gera
      Intermediária 20/12/2026 → gera
      Intermediária 31/12/2026 → gera
      Intermediária 01/01/2027 → não gera (mês calculado é dez/2026, mas o
                                 vencimento efetivo da parcela é jan/2027)
    """
    from contratos.models import (
        Contrato, PrestacaoIntermediaria, StatusContrato, TipoAmortizacao, TipoCorrecao,
    )
    from tests.fixtures.factories import CompradorFactory
    imob = ImobiliariaFactory()
    ContaBancariaFactory(imobiliaria=imob, principal=True, cobranca_registrada=True)
    contrato = Contrato.objects.create(
        imobiliaria=imob, imovel=ImovelFactory(imobiliaria=imob, disponivel=False),
        comprador=CompradorFactory(), numero_contrato='CTR-D07',
        data_contrato=date(2025, 12, 1), data_primeiro_vencimento=date(2026, 1, 10),
        valor_total=Decimal('240000.00'), valor_entrada=Decimal('24000.00'),
        numero_parcelas=24, dia_vencimento=10,
        tipo_amortizacao=TipoAmortizacao.PRICE, tipo_correcao=TipoCorrecao.FIXO,
        status=StatusContrato.ATIVO,
    )
    inters = {}
    for seq, mes_rel, efetivo in [(1, 12, date(2026, 12, 20)),
                                  (2, 12, date(2026, 12, 31)),
                                  (3, 12, date(2027, 1, 1))]:
        it = PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=seq, mes_vencimento=mes_rel,
            valor=Decimal('5000.00'),
        )
        p = it.gerar_parcela()
        p.data_vencimento = efetivo
        p.save(update_fields=['data_vencimento'])
        inters[efetivo] = it
    return contrato, inters


@pytest.mark.django_db
class TestD07Intermediarias:
    def _imobs(self, contrato):
        from core.models import Imobiliaria
        return Imobiliaria.objects.filter(pk=contrato.imobiliaria_id)

    def test_vencimento_efetivo_e_o_da_parcela_vinculada(self, contrato_dez26):
        _, inters = contrato_dez26
        it = inters[date(2027, 1, 1)]
        assert it.data_vencimento == date(2026, 12, 10)          # calculado
        assert it.data_vencimento_efetiva == date(2027, 1, 1)    # efetivo

    def test_previa_dez_2026_quantidade_1(self, contrato_dez26):
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        contrato, _ = contrato_dez26
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato), quantidade=1, mes=12, ano=2026)
        assert conf['kpis']['a_gerar'] == 1          # normal 10/12/2026
        assert conf['kpis']['intermediarias'] == 2   # 20/12 e 31/12

    def test_geracao_dez_2026_quantidade_1(self, contrato_dez26, staff):
        from financeiro.models import StatusBoleto
        contrato, _ = contrato_dez26
        with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'contratos', 'contrato_ids': [contrato.pk], 'quantidade': 1,
                'mes': 12, 'ano': 2026, 'incluir_intermediarias': True,
            }), content_type='application/json')
        assert r.json()['total_gerados'] == 3
        gerados = dict(contrato.parcelas.filter(status_boleto=StatusBoleto.GERADO)
                       .values_list('data_vencimento', 'tipo_parcela'))
        assert gerados == {
            date(2026, 12, 10): 'NORMAL',
            date(2026, 12, 20): 'INTERMEDIARIA',
            date(2026, 12, 31): 'INTERMEDIARIA',
        }
        nao = contrato.parcelas.get(data_vencimento=date(2027, 1, 1))
        assert nao.status_boleto == StatusBoleto.NAO_GERADO

    def test_intermediarias_adicionais_no_intervalo_coberto(self, contrato_dez26):
        """Quantidade 2 cobre dez/2026 e jan/2027: as 3 intermediárias entram,
        além das 2 normais (não contam na quantidade)."""
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        contrato, _ = contrato_dez26
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato), quantidade=2, mes=12, ano=2026)
        assert conf['kpis']['a_gerar'] == 2
        assert conf['kpis']['intermediarias'] == 3

    def test_respeita_a_opcao_de_inclusao(self, contrato_dez26):
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        contrato, _ = contrato_dez26
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato), quantidade=1, mes=12, ano=2026,
            incluir_intermediarias=False)
        assert conf['kpis']['intermediarias'] == 0

    def test_intermediaria_sem_parcela_usa_vencimento_calculado(self, contrato_dez26):
        from contratos.models import PrestacaoIntermediaria
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        contrato, _ = contrato_dez26
        # mês relativo 13 → 10/01/2027 (sem parcela vinculada)
        PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=4, mes_vencimento=13,
            valor=Decimal('5000.00'))
        svc = GeracaoBoletosService()
        dez = svc.obter_conferencia(self._imobs(contrato), quantidade=1, mes=12, ano=2026)
        jan = svc.obter_conferencia(self._imobs(contrato), quantidade=1, mes=1, ano=2027)
        assert dez['kpis']['intermediarias'] == 2
        assert jan['kpis']['intermediarias'] == 2   # 01/01 (efetivo) e 10/01 (calculado)


# =============================================================================
# D08 — mesma seleção em todas as operações + propagação + bugs do hub
# =============================================================================

@pytest.mark.django_db
class TestD08SelecaoCompartilhada:
    def _cenario(self, contrato_fixo):
        contrato, conta = contrato_fixo
        hoje = timezone.localdate()
        prox = _mes_seguinte(hoje)
        _parcela(contrato, prox.replace(day=10))                       # na competência
        _parcela(contrato, _mes_seguinte(prox).replace(day=10))        # mês seguinte
        return contrato, prox

    def test_passo1_previa_indicador_e_geracao_contam_igual(self, contrato_fixo, staff):
        contrato, prox = self._cenario(contrato_fixo)
        q = {'imobiliaria': contrato.imobiliaria_id, 'mes': prox.month, 'ano': prox.year}

        estado = staff.get(reverse('financeiro:api_cobranca_estado'), q).json()['estado']
        previa = staff.get(reverse('financeiro:boletos_painel'), q).context['kpis']
        saude = staff.get(reverse('financeiro:api_conciliacao_saude'), q).json()
        assert estado['a_gerar'] == 1
        assert previa['a_gerar'] + previa['intermediarias'] == 1
        assert saude['indicadores']['aguardando_geracao']['qtd'] == 1

        with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
            r = staff.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps({
                'escopo': 'imobiliaria', 'imobiliaria_id': contrato.imobiliaria_id,
                'quantidade': 1, 'incluir_intermediarias': True,
                'mes': prox.month, 'ano': prox.year,
            }), content_type='application/json')
        assert r.json()['total_gerados'] == 1

    def test_passo1_do_hub_respeita_competencia(self, contrato_fixo, staff):
        """Bug HU-25: o passo 1 chamava a conferência sem mês/ano."""
        contrato, prox = self._cenario(contrato_fixo)
        atual = timezone.localdate()
        r = staff.get(reverse('financeiro:api_cobranca_estado'),
                      {'imobiliaria': contrato.imobiliaria_id, 'mes': atual.month, 'ano': atual.year})
        assert r.json()['estado']['a_gerar'] == 0
        assert r.json()['estado']['passo1'] == 'concluido'

    def test_acao_principal_do_hub_leva_a_competencia(self, contrato_fixo, staff):
        """Bug HU-25: o "gerar e preparar remessa" não mandava mês/ano.

        Revisão de UX (HU-25): o botão encadeado, que gerava sem prévia, deu
        lugar a "Continuar cobrança do mês", que abre a etapa pendente com a
        imobiliária e a competência do hub.
        """
        contrato, prox = self._cenario(contrato_fixo)
        r = staff.get(reverse('financeiro:cobranca_hub'),
                      {'imobiliaria': contrato.imobiliaria_id, 'mes': prox.month, 'ano': prox.year})
        html = r.content.decode().replace('&amp;', '&')
        q = f'imobiliaria={contrato.imobiliaria_id}&mes={prox.month}&ano={prox.year}'
        assert r.context['proximo_url'] == f"{reverse('financeiro:boletos_painel')}?{q}"
        assert f'href="{reverse("financeiro:boletos_painel")}?{q}" class="btn btn-primary" id="btnContinuar"' in html
        assert 'btnEncadear' not in html

    def test_passo3_conta_so_a_competencia(self, contrato_fixo, staff):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_fixo
        hoje = timezone.localdate()
        prox = _mes_seguinte(hoje).replace(day=10)
        p = _parcela(contrato, prox, StatusBoleto.REGISTRADO, conta_bancaria=conta)
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ENVIADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p, status=ItemRemessa.Status.ATIVO)

        def _estado(d):
            return staff.get(reverse('financeiro:api_cobranca_estado'), {
                'imobiliaria': contrato.imobiliaria_id, 'mes': d.month, 'ano': d.year,
            }).json()['estado']

        no_mes = _estado(prox)
        assert no_mes['a_conciliar_arquivos'] == 1 and no_mes['a_conciliar_boletos'] == 1
        outro = _estado(hoje)
        assert outro['a_conciliar_arquivos'] == 0 and outro['a_conciliar_boletos'] == 0

    def test_competencia_propagada_nos_links(self, contrato_fixo, staff):
        contrato, prox = self._cenario(contrato_fixo)
        q = f'imobiliaria={contrato.imobiliaria_id}&mes={prox.month}&ano={prox.year}'
        html = staff.get(reverse('financeiro:boletos_painel'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': prox.month, 'ano': prox.year,
        }).content.decode().replace('&amp;', '&')
        assert f"{reverse('financeiro:remessa_painel')}?{q}" in html
        assert f"{reverse('financeiro:cobranca_hub')}?{q}" in html
        html = staff.get(reverse('financeiro:painel_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': prox.month, 'ano': prox.year,
        }).content.decode().replace('&amp;', '&')
        assert f"{reverse('financeiro:cobranca_hub')}?{q}" in html

    def test_recebido_continua_pela_data_de_pagamento(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        hoje = timezone.localdate()
        prox = _mes_seguinte(hoje)
        # parcela da competência seguinte, paga hoje (antecipação)
        p = _parcela(contrato, prox.replace(day=10), 'PAGO', pago=True, data_pagamento=hoje)
        HistoricoPagamentoFactory(parcela=p, data_pagamento=hoje, valor_pago=Decimal('1000.00'))
        q = {'imobiliaria': contrato.imobiliaria_id}
        atual = staff.get(reverse('financeiro:api_conciliacao_saude'),
                          {**q, 'mes': hoje.month, 'ano': hoje.year}).json()
        seguinte = staff.get(reverse('financeiro:api_conciliacao_saude'),
                             {**q, 'mes': prox.month, 'ano': prox.year}).json()
        assert atual['indicadores']['recebido']['valor'] == 1000.0
        assert seguinte['indicadores']['recebido']['valor'] == 0.0


@pytest.mark.django_db
class TestAvisoRemessaConcluida:
    """Bug HU-23: aviso com remessa não enviada e ignorando os filtros."""

    def _enviada(self, conta, contrato, venc):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        p = _parcela(contrato, venc, StatusBoleto.REGISTRADO, conta_bancaria=conta)
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ENVIADO,
                                    data_envio=timezone.now())
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p, status=ItemRemessa.Status.ATIVO)

    def _gerada_nao_enviada(self, conta, contrato, venc):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        p = _parcela(contrato, venc, StatusBoleto.GERADO, conta_bancaria=conta)
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p, status=ItemRemessa.Status.ATIVO)

    def _concluido(self, staff, **params):
        r = staff.get(reverse('financeiro:remessa_painel'), params)
        assert r.status_code == 200
        return r.context['mes_concluido']

    def test_tudo_enviado_mostra_aviso(self, contrato_fixo, staff):
        contrato, conta = contrato_fixo
        self._enviada(conta, contrato, _fim_mes(timezone.localdate()))
        assert self._concluido(staff) is True

    def test_remessa_gerada_e_nao_enviada_nao_conclui(self, contrato_fixo, staff):
        contrato, conta = contrato_fixo
        venc = _fim_mes(timezone.localdate())
        self._enviada(conta, contrato, venc)
        outra = ContaBancariaFactory(imobiliaria=contrato.imobiliaria, principal=False,
                                     cobranca_registrada=True)
        self._gerada_nao_enviada(outra, contrato, venc)
        assert self._concluido(staff) is False

    def test_respeita_filtro_de_imobiliaria(self, contrato_fixo, staff):
        contrato, conta = contrato_fixo
        self._enviada(conta, contrato, _fim_mes(timezone.localdate()))
        outra_imob = ImobiliariaFactory()
        assert self._concluido(staff, imobiliaria=outra_imob.pk) is False
        assert self._concluido(staff, imobiliaria=contrato.imobiliaria_id) is True

    def test_respeita_filtro_de_competencia(self, contrato_fixo, staff):
        contrato, conta = contrato_fixo
        hoje = timezone.localdate()
        self._enviada(conta, contrato, _fim_mes(hoje))
        prox = _mes_seguinte(hoje)
        assert self._concluido(staff, mes=prox.month, ano=prox.year) is False
        assert self._concluido(staff, mes=hoje.month, ano=hoje.year) is True


# =============================================================================
# D09 — carteira a vencer / vencidas e indicadores separados
# =============================================================================

@pytest.mark.django_db
class TestD09Carteira:
    def _saude(self, staff, contrato):
        hoje = timezone.localdate()
        r = staff.get(reverse('financeiro:api_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
        })
        assert r.status_code == 200
        return r.json()

    @pytest.mark.parametrize('situacao,a_vencer,vencida', [
        ('futura_sem_boleto', True, False),
        ('futura_com_boleto', True, False),
        ('vence_hoje', True, False),
        ('vencida_sem_boleto', False, True),
        ('vencida_com_boleto', False, True),
        ('paga_integralmente', False, False),
        ('boleto_cancelado_parcela_aberta', True, False),  # D32: a parcela é a referência
    ])
    def test_tabela_d09(self, contrato_fixo, staff, situacao, a_vencer, vencida):
        from financeiro.models import StatusBoleto
        contrato, conta = contrato_fixo
        hoje = timezone.localdate()
        futuro, passado = hoje + timedelta(days=40), hoje - timedelta(days=10)
        criar = {
            'futura_sem_boleto': lambda: _parcela(contrato, futuro),
            'futura_com_boleto': lambda: _parcela(contrato, futuro, StatusBoleto.REGISTRADO),
            'vence_hoje': lambda: _parcela(contrato, hoje, StatusBoleto.GERADO),
            'vencida_sem_boleto': lambda: _parcela(contrato, passado),
            'vencida_com_boleto': lambda: _parcela(contrato, passado, StatusBoleto.VENCIDO),
            'paga_integralmente': lambda: _parcela(
                contrato, futuro, StatusBoleto.PAGO, pago=True, data_pagamento=hoje,
                valor_pago=Decimal('1000.00')),
            'boleto_cancelado_parcela_aberta': lambda: _parcela(contrato, futuro, StatusBoleto.CANCELADO),
        }
        criar[situacao]()

        ind = self._saude(staff, contrato)['indicadores']
        assert (ind['carteira_a_vencer']['qtd'] == 1) is a_vencer
        assert (ind['vencidas']['qtd'] == 1) is vencida

    def test_contrato_cancelado_fica_fora(self, staff):
        from contratos.models import StatusContrato
        c = ContratoFactory(status=StatusContrato.CANCELADO)
        c.parcelas.all().delete()
        hoje = timezone.localdate()
        _parcela(c, hoje + timedelta(days=5))
        _parcela(c, hoje - timedelta(days=5), 'GERADO')
        ind = self._saude(staff, c)['indicadores']
        assert ind['carteira_a_vencer']['qtd'] == 0 and ind['vencidas']['qtd'] == 0

    def test_indicadores_separados(self, contrato_fixo, staff):
        from financeiro.models import StatusBoleto
        contrato, _ = contrato_fixo
        hoje = timezone.localdate()
        _parcela(contrato, _fim_mes(hoje))                                     # futura sem boleto, na competência
        _parcela(contrato, hoje + timedelta(days=60), valor_atual=Decimal('2000.00'))  # futura sem boleto
        _parcela(contrato, hoje + timedelta(days=40), StatusBoleto.REGISTRADO,
                 valor_atual=Decimal('3000.00'))                               # boleto a vencer
        _parcela(contrato, hoje - timedelta(days=3), StatusBoleto.VENCIDO,
                 valor_atual=Decimal('500.00'))                                # vencida
        paga = _parcela(contrato, hoje - timedelta(days=20), StatusBoleto.PAGO, pago=True,
                        data_pagamento=hoje, valor_pago=Decimal('700.00'))
        HistoricoPagamentoFactory(parcela=paga, data_pagamento=hoje, valor_pago=Decimal('700.00'))

        ind = self._saude(staff, contrato)['indicadores']
        assert ind['carteira_a_vencer'] == {'qtd': 3, 'valor': 6000.0}
        assert ind['boletos_a_vencer'] == {'qtd': 1, 'valor': 3000.0}
        assert ind['aguardando_geracao'] == {'qtd': 1, 'valor': 1000.0}
        # Decisão 7: vencidas com juros e multa até hoje (500 + 2% + 1% a.m. × 3/30).
        assert ind['vencidas'] == {'qtd': 1, 'valor': 510.5}
        assert ind['recebido'] == {'qtd': 1, 'valor': 700.0}

    def test_intermediaria_sem_parcela_entra_a_vencer(self, contrato_fixo, staff):
        from contratos.models import PrestacaoIntermediaria
        contrato, _ = contrato_fixo
        it = PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=1, mes_vencimento=12,
            valor=Decimal('5000.00'))
        assert it.data_vencimento_efetiva >= timezone.localdate()
        ind = self._saude(staff, contrato)['indicadores']
        assert ind['carteira_a_vencer'] == {'qtd': 1, 'valor': 5000.0}
        assert ind['boletos_a_vencer']['qtd'] == 0

    def test_tela_mostra_indicadores_separados(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        _parcela(contrato, timezone.localdate() + timedelta(days=40))
        html = staff.get(reverse('financeiro:painel_conciliacao_saude'),
                         {'imobiliaria': contrato.imobiliaria_id}).content.decode()
        for rotulo in ('Carteira a vencer', 'Boletos a vencer', 'Aguardando geração',
                       'Vencidas', 'Recebido no mês'):
            assert rotulo in html


@pytest.mark.django_db
class TestFaixaAtrasoBateComLinhas:
    """Bug HU-26: o contador da faixa contava parcelas sem boleto que a tabela
    (só boletos, até 100 linhas) não mostrava."""

    def test_contador_igual_as_linhas_da_faixa(self, contrato_fixo, staff):
        from financeiro.models import StatusBoleto
        contrato, _ = contrato_fixo
        hoje = timezone.localdate()
        _parcela(contrato, hoje - timedelta(days=10))                         # sem boleto
        _parcela(contrato, hoje - timedelta(days=20), StatusBoleto.VENCIDO)   # com boleto
        _parcela(contrato, hoje - timedelta(days=45), StatusBoleto.VENCIDO)   # outra faixa
        _parcela(contrato, hoje + timedelta(days=5))                          # a vencer

        for faixa, esperado in (('d1_30', 2), ('d31_60', 1), ('a_vencer', 1), ('d60_mais', 0)):
            r = staff.get(reverse('financeiro:painel_conciliacao_saude'), {
                'imobiliaria': contrato.imobiliaria_id, 'faixa': faixa,
            })
            assert r.context['aging'][faixa]['qtd'] == esperado
            assert len(r.context['pendencias']) == esperado == r.context['pendencias_total']
            assert {p.bucket for p in r.context['pendencias']} <= {faixa}

    def test_tela_limita_mas_informa_e_csv_traz_tudo(self, contrato_fixo, staff):
        contrato, _ = contrato_fixo
        hoje = timezone.localdate()
        for i in range(5):
            _parcela(contrato, hoje - timedelta(days=i + 1))
        base = {'imobiliaria': contrato.imobiliaria_id, 'faixa': 'd1_30'}
        with patch('financeiro.views.LIMITE_PENDENCIAS_TELA', 3):
            r = staff.get(reverse('financeiro:painel_conciliacao_saude'), base)
            assert len(r.context['pendencias']) == 3
            assert r.context['pendencias_total'] == 5
            assert 'mostrando 3 de 5' in r.content.decode()
            csv = staff.get(reverse('financeiro:painel_conciliacao_saude'),
                            {**base, 'formato': 'csv'})
        assert csv['Content-Type'].startswith('text/csv')
        linhas = csv.content.decode('utf-8-sig').strip().splitlines()
        assert len(linhas) == 1 + 5   # cabeçalho + todas as linhas da faixa

    def test_intermediaria_sem_parcela_aparece_na_tabela(self, contrato_fixo, staff):
        from contratos.models import PrestacaoIntermediaria
        contrato, _ = contrato_fixo
        PrestacaoIntermediaria.objects.create(
            contrato=contrato, numero_sequencial=1, mes_vencimento=12,
            valor=Decimal('5000.00'))
        r = staff.get(reverse('financeiro:painel_conciliacao_saude'),
                      {'imobiliaria': contrato.imobiliaria_id, 'faixa': 'a_vencer'})
        assert r.context['pendencias_total'] == r.context['aging']['a_vencer']['qtd'] == 1
        assert 'Intermediária sem boleto' in r.content.decode()


@pytest.mark.django_db
class TestIsolamentoImobiliaria:
    def test_carteira_de_outra_imobiliaria_nao_aparece(self, contrato_fixo):
        """Usuário comum só vê a carteira das suas imobiliárias."""
        from core.models import AcessoUsuario
        contrato, _ = contrato_fixo
        _parcela(contrato, timezone.localdate() + timedelta(days=10))
        minha = ImobiliariaFactory()
        u = User.objects.create_user('comp_comum', password='x')
        AcessoUsuario.objects.create(usuario=u, imobiliaria=minha, contabilidade=minha.contabilidade)
        c = Client()
        c.force_login(u)
        hoje = timezone.localdate()
        r = c.get(reverse('financeiro:api_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
        })
        assert r.status_code == 200
        assert r.json()['indicadores']['carteira_a_vencer']['qtd'] == 0
