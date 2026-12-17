"""
Correções do ciclo de cobrança (revisão das HUs com o código).

Cobre:
  - HU-23 RN-18/RN-20: boleto rejeitado volta numa remessa avulsa (escopo boleto)
  - HU-23 RN-14: excluir remessa devolve a GERADO mesmo com item REJEITADO
    antigo ou item em remessa com ERRO
  - HU-25: remessa gerada e não enviada deixa o Passo 2 "aguardando"
  - HU-24 RN-08: competência (mês/ano) filtra conferência e geração
  - HU-07: carnê (PDF só em boleto_pdf_db) entra no download individual e no ZIP
  - HU-26: rejeitados ainda pendentes e aging com parcelas vencidas sem boleto
"""
import io
import json
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from tests.fixtures.factories import (
    ArquivoRemessaFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ItemRemessaFactory,
    ParcelaFactory,
)

User = get_user_model()


@pytest.fixture
def staff_cli(db):
    u = User.objects.create_user('ciclo_staff', password='x', is_staff=True, is_superuser=True)
    c = Client()
    c.force_login(u)
    return u, c


@pytest.fixture
def contrato_limpo(db):
    """Contrato sem as parcelas automáticas (cada cenário cria as suas)."""
    c = ContratoFactory()
    c.parcelas.all().delete()
    conta = ContaBancariaFactory(imobiliaria=c.imobiliaria, cobranca_registrada=True)
    return c, conta


_seq_nn = iter(range(1, 10_000))


def _boleto(contrato, conta, status, vencimento=None, **extra):
    dados = dict(
        contrato=contrato, conta_bancaria=conta, status_boleto=status,
        data_vencimento=vencimento or date.today() + timedelta(days=10),
        nosso_numero=extra.pop('nosso_numero', f'{next(_seq_nn):08d}'),
        valor_boleto=Decimal('7500.00'),
    )
    dados.update(extra)
    return ParcelaFactory(**dados)


# ---------------------------------------------------------------------------
# HU-23 RN-18 / RN-20 — remessa avulsa de boleto rejeitado
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestRemessaAvulsaRejeitado:
    def test_boleto_rejeitado_volta_na_remessa_avulsa(self, contrato_limpo):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        from financeiro.services.cnab_service import CNABService
        contrato, conta = contrato_limpo
        p = _boleto(contrato, conta, StatusBoleto.GERADO)
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ENVIADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p, status=ItemRemessa.Status.REJEITADO)

        res = CNABService().resolver_parcela_ids_por_escopo('boleto', parcela_id=p.pk)

        assert res['erro'] is None
        assert res['parcela_ids'] == [p.pk]

    def test_boleto_com_item_ativo_continua_bloqueado(self, contrato_limpo):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        from financeiro.services.cnab_service import CNABService
        contrato, conta = contrato_limpo
        p = _boleto(contrato, conta, StatusBoleto.GERADO)
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p)

        res = CNABService().resolver_parcela_ids_por_escopo('boleto', parcela_id=p.pk)

        assert res['parcela_ids'] == []
        assert 'remessa ativa' in res['erro']


# ---------------------------------------------------------------------------
# HU-23 RN-14 — excluir remessa devolve o boleto a GERADO
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestExcluirRemessaDevolveBoleto:
    def _excluir(self, c, arq):
        from core.hashids_utils import encode_id
        return c.post(reverse('financeiro:excluir_remessa', kwargs={'hid': encode_id(arq.pk)}))

    def test_item_rejeitado_antigo_nao_segura_o_boleto(self, contrato_limpo, staff_cli):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.REGISTRADO)
        antiga = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.PROCESSADO)
        ItemRemessaFactory(arquivo_remessa=antiga, parcela=p, status=ItemRemessa.Status.REJEITADO)
        nova = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=nova, parcela=p)

        resp = self._excluir(c, nova)

        assert resp.status_code == 200 and resp.json()['sucesso'] is True
        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.GERADO

    def test_item_em_remessa_com_erro_nao_segura_o_boleto(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.REGISTRADO)
        com_erro = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ERRO)
        ItemRemessaFactory(arquivo_remessa=com_erro, parcela=p)
        nova = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=nova, parcela=p)

        self._excluir(c, nova)

        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.GERADO

    def test_item_ativo_em_outra_remessa_enviada_mantem_registrado(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.REGISTRADO)
        enviada = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ENVIADO)
        ItemRemessaFactory(arquivo_remessa=enviada, parcela=p)
        nova = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=nova, parcela=p)

        self._excluir(c, nova)

        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.REGISTRADO


# ---------------------------------------------------------------------------
# HU-25 — Passo 2 só conclui com as remessas da competência enviadas
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestHubRemessaNaoEnviada:
    def _estado(self, c, contrato):
        hoje = date.today()
        r = c.get(reverse('financeiro:api_cobranca_estado'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
        })
        assert r.status_code == 200
        return r.json()['estado']

    def test_remessa_gerada_nao_enviada_deixa_passo2_aguardando(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.REGISTRADO, vencimento=date.today())
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p)

        estado = self._estado(c, contrato)

        assert estado['passo1'] == 'concluido'
        assert estado['passo2'] == 'aguardando'
        assert estado['remessas_nao_enviadas'] == 1
        assert estado['ciclo_concluido'] is False

    def test_remessa_enviada_conclui_passo2(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.REGISTRADO, vencimento=date.today())
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.ENVIADO)
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p)

        estado = self._estado(c, contrato)

        assert estado['passo2'] == 'concluido'
        assert estado['passo3'] == 'pendente'  # aguarda o retorno do banco


# ---------------------------------------------------------------------------
# HU-24 RN-08 — competência na conferência e na geração
# ---------------------------------------------------------------------------

@pytest.fixture
def contrato_hu24(db):
    """Contrato FIXO com 12 parcelas NAO_GERADO (fev/2025 a jan/2026, dia 1)."""
    from contratos.models import TipoCorrecao
    from financeiro.models import StatusBoleto, TipoParcela
    c = ContratoFactory(
        data_contrato=date(2025, 1, 1), data_primeiro_vencimento=date(2025, 2, 1),
        dia_vencimento=1, tipo_correcao=TipoCorrecao.FIXO,
    )
    conta = ContaBancariaFactory(imobiliaria=c.imobiliaria, cobranca_registrada=True)
    c.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).update(
        status_boleto=StatusBoleto.NAO_GERADO, pago=False, conta_bancaria=conta,
    )
    return c


def _lote_ok(pares, tamanho_lote=15, falhar_no=None):
    from financeiro.models import StatusBoleto
    for parcela, _conta in pares:
        parcela.status_boleto = StatusBoleto.GERADO
        parcela.nosso_numero = f'NN{parcela.pk}'
        parcela.save(update_fields=['status_boleto', 'nosso_numero'])
    return {'gerados': len(pares), 'erros': []}


@pytest.mark.django_db
class TestCompetenciaGeracao:
    def _imobs(self, contrato):
        from core.models import Imobiliaria
        return Imobiliaria.objects.filter(pk=contrato.imobiliaria_id)

    def test_conferencia_filtra_pela_competencia(self, contrato_hu24):
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato_hu24), quantidade=1, incluir_intermediarias=False,
            mes=6, ano=2025,
        )
        assert conf['kpis']['a_gerar'] == 1
        p_jun = contrato_hu24.parcelas.get(data_vencimento=date(2025, 6, 1))
        assert conf['kpis']['valor_total'] == p_jun.valor_atual

    def test_competencia_sem_parcela_no_mes_nao_lista(self, contrato_hu24):
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato_hu24), quantidade=1, incluir_intermediarias=False,
            mes=6, ano=2027,
        )
        assert conf['kpis']['a_gerar'] == 0

    def test_quantidade_maior_parte_da_competencia(self, contrato_hu24):
        from financeiro.services.geracao_boletos_service import (
            GeracaoBoletosService, janela_competencia,
        )
        inicio, fim, _ = janela_competencia(6, 2025, 3)
        elegiveis, _ = GeracaoBoletosService().proximas_elegiveis(
            contrato_hu24, 3, inicio=inicio, fim=fim,
        )
        assert [p.data_vencimento for p in elegiveis] == [
            date(2025, 6, 1), date(2025, 7, 1), date(2025, 8, 1),
        ]

    def test_sem_competencia_usa_a_atual(self, contrato_hu24):
        # D06: sem mês/ano vale a competência atual (antes: próximas pendentes
        # de qualquer mês). O contrato vence em 2025, então nada a gerar hoje.
        from unittest.mock import patch as _patch
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        conf = GeracaoBoletosService().obter_conferencia(
            self._imobs(contrato_hu24), quantidade=2, incluir_intermediarias=False,
        )
        assert conf['kpis']['a_gerar'] == 0
        with _patch('django.utils.timezone.localdate', return_value=date(2025, 6, 15)):
            conf = GeracaoBoletosService().obter_conferencia(
                self._imobs(contrato_hu24), quantidade=2, incluir_intermediarias=False,
            )
        assert conf['kpis']['a_gerar'] == 2

    def test_intermediaria_fora_da_competencia_nao_entra(self, contrato_hu24):
        from contratos.models import PrestacaoIntermediaria
        from financeiro.services.geracao_boletos_service import GeracaoBoletosService
        # mes_vencimento=3 → vence em 01/04/2025
        PrestacaoIntermediaria.objects.create(
            contrato=contrato_hu24, numero_sequencial=1, mes_vencimento=3,
            valor=Decimal('5000.00'),
        )
        svc = GeracaoBoletosService()
        fora = svc.obter_conferencia(self._imobs(contrato_hu24), mes=6, ano=2025)
        dentro = svc.obter_conferencia(self._imobs(contrato_hu24), mes=4, ano=2025)
        assert fora['kpis']['intermediarias'] == 0
        assert dentro['kpis']['intermediarias'] == 1

    def test_painel_aplica_competencia_do_get(self, contrato_hu24, staff_cli):
        _, c = staff_cli
        resp = c.get(reverse('financeiro:boletos_painel'), {'mes': 6, 'ano': 2027})
        assert resp.status_code == 200
        assert resp.context['kpis']['a_gerar'] == 0

    def test_gerar_respeita_competencia(self, contrato_hu24, staff_cli):
        from financeiro.models import StatusBoleto
        _, c = staff_cli
        with patch('financeiro.services.boleto_service.BoletoService.gerar_boletos_lote',
                   side_effect=_lote_ok), \
             patch('financeiro.services.geracao_boletos_service.GeracaoBoletosService.notificar_lote'):
            resp = c.post(
                reverse('financeiro:boletos_painel_gerar'),
                data=json.dumps({
                    'escopo': 'contratos', 'contrato_ids': [contrato_hu24.pk],
                    'quantidade': 1, 'incluir_intermediarias': False,
                    'mes': 6, 'ano': 2025,
                }),
                content_type='application/json',
            )
        assert resp.json()['total_gerados'] == 1
        gerada = contrato_hu24.parcelas.get(status_boleto=StatusBoleto.GERADO)
        assert gerada.data_vencimento == date(2025, 6, 1)


# ---------------------------------------------------------------------------
# HU-07 — carnê com PDF só em boleto_pdf_db
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestDownloadCarneDb:
    PDF = b'%PDF-1.4 carne'

    def test_download_individual_usa_pdf_db(self, contrato_limpo, staff_cli):
        from core.hashids_utils import encode_id
        from financeiro.models import StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        p = _boleto(contrato, conta, StatusBoleto.GERADO, boleto_pdf_db=self.PDF)

        resp = c.get(reverse('financeiro:download_boleto', kwargs={'hid': encode_id(p.pk)}))

        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert resp.content == self.PDF

    def test_zip_traz_o_boleto_de_cada_parcela_e_nao_o_lote(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusBoleto
        from financeiro.services.boleto_service import BoletoService
        from tests.fixtures.pdf import pdf_minimo
        contrato, conta = contrato_limpo
        _, c = staff_cli
        # Geração em lote: as duas parcelas guardam o PDF do LOTE inteiro.
        lote = pdf_minimo('lote p1', 'lote p2')
        p1 = _boleto(contrato, conta, StatusBoleto.GERADO, boleto_pdf_db=lote)
        p2 = _boleto(contrato, conta, StatusBoleto.GERADO, boleto_pdf_db=lote)
        _boleto(contrato, conta, StatusBoleto.NAO_GERADO)  # sem PDF: fora do ZIP
        individuais = {p1.pk: pdf_minimo('so p1'), p2.pk: pdf_minimo('so p2')}

        def _reimprimir(self_svc, parcelas, conta_bancaria):
            (p,) = parcelas
            return {'sucesso': True, 'pdf_content': individuais[p.pk]}

        with patch.object(BoletoService, 'gerar_carne', autospec=True,
                          side_effect=_reimprimir) as mock_reimp:
            resp = c.get(reverse('financeiro:download_zip_boletos',
                                 kwargs={'contrato_id': contrato.pk}))

        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/zip'
        zf = zipfile.ZipFile(io.BytesIO(resp.content))
        nomes = zf.namelist()
        assert len(nomes) == 2
        assert mock_reimp.call_count == 2
        # Bug 44: cada arquivo é o boleto da própria parcela, não o lote.
        for p in (p1, p2):
            (nome,) = [n for n in nomes if f'{p.numero_parcela:03d}' in n]
            assert zf.read(nome) == individuais[p.pk]


# ---------------------------------------------------------------------------
# HU-26 — rejeitados pendentes e aging de parcelas não pagas
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestConciliacaoRejeitadosEAging:
    def _saude(self, c, contrato):
        hoje = date.today()
        r = c.get(reverse('financeiro:api_conciliacao_saude'), {
            'imobiliaria': contrato.imobiliaria_id, 'mes': hoje.month, 'ano': hoje.year,
        })
        assert r.status_code == 200
        return r.json()

    def _rejeitado(self, conta, parcela):
        from financeiro.models import ItemRemessa, StatusArquivoRemessa
        arq = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.PROCESSADO)
        return ItemRemessaFactory(arquivo_remessa=arq, parcela=parcela,
                                  status=ItemRemessa.Status.REJEITADO)

    def test_rejeitados_ignora_reincluido_e_pago(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        # 1) rejeitado ainda pendente → conta
        pendente = _boleto(contrato, conta, StatusBoleto.GERADO)
        self._rejeitado(conta, pendente)
        # 2) rejeitado e reincluído numa remessa mais nova → não conta
        reincluido = _boleto(contrato, conta, StatusBoleto.REGISTRADO)
        self._rejeitado(conta, reincluido)
        nova = ArquivoRemessaFactory(conta_bancaria=conta, status=StatusArquivoRemessa.GERADO)
        ItemRemessaFactory(arquivo_remessa=nova, parcela=reincluido)
        # 3) rejeitado e depois pago → não conta
        pago = _boleto(contrato, conta, StatusBoleto.PAGO, pago=True,
                       data_pagamento=date.today(), valor_pago=Decimal('7500.00'))
        self._rejeitado(conta, pago)

        data = self._saude(c, contrato)

        assert data['rejeitados'] == 1

    def test_aging_inclui_parcela_vencida_sem_boleto(self, contrato_limpo, staff_cli):
        from financeiro.models import StatusBoleto
        contrato, conta = contrato_limpo
        _, c = staff_cli
        _boleto(contrato, conta, StatusBoleto.NAO_GERADO, nosso_numero='',
                vencimento=date.today() - timedelta(days=10))
        _boleto(contrato, conta, StatusBoleto.GERADO,
                vencimento=date.today() - timedelta(days=45))

        data = self._saude(c, contrato)

        aging = data['aging']
        assert aging['d1_30']['qtd'] == 1
        assert aging['d31_60']['qtd'] == 1
        assert data['vencido_qtd'] == 2
