"""
Revisão de UX, entrega 2 "Rotina da contadora" (HU-24, HU-25, HU-23 remessa).

  - HU-24: prévia do lote no servidor (exclusões por grupo, valor, conta
    usada e o número exato do botão) e revalidação na confirmação: se o lote
    mudou desde a prévia, nada é gerado e a diferença é devolvida.
  - HU-25: "Continuar cobrança do mês" leva à etapa pendente da competência;
    progresso por conta, separando contas integradas por API das por arquivo.
  - HU-23 (bug 24 da conferência): estados do arquivo para enviar ao banco
    (gerado, baixado, enviado, parcialmente confirmado, confirmado), marcação
    de envio auditada e situação por conta com recusas agrupadas.
"""
import calendar
import json
from datetime import timedelta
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
    ImobiliariaFactory,
    ImovelFactory,
    ItemRemessaFactory,
    ParcelaFactory,
)

User = get_user_model()

LOTE = 'financeiro.services.boleto_service.BoletoService.gerar_boletos_lote'
NOTIFICAR = 'financeiro.services.geracao_boletos_service.GeracaoBoletosService.notificar_lote'
PODE_GERAR = 'contratos.models.Contrato.pode_gerar_boleto'


def _lote_ok(pares, *a, **kw):
    from financeiro.models import StatusBoleto
    for parcela, _conta in pares:
        parcela.status_boleto = StatusBoleto.GERADO
        parcela.nosso_numero = f'NN{parcela.pk}'
        parcela.save(update_fields=['status_boleto', 'nosso_numero'])
    return {'gerados': len(pares), 'erros': []}


def _competencia():
    """Mês seguinte (vencimentos no futuro, elegíveis para o arquivo)."""
    hoje = timezone.localdate()
    fim = hoje.replace(day=calendar.monthrange(hoje.year, hoje.month)[1])
    return (fim + timedelta(days=1)).replace(day=10)


@pytest.fixture
def staff(db):
    u = User.objects.create_user('ux2_staff', password='x', is_staff=True, is_superuser=True)
    c = Client()
    c.force_login(u)
    c.user = u
    return c


@pytest.fixture
def imob_conta(db):
    imob = ImobiliariaFactory(nome='Imob UX2')
    conta = ContaBancariaFactory(imobiliaria=imob, principal=True, cobranca_registrada=True,
                                 descricao='Conta Cobrança')
    return imob, conta


def _contrato(imob, numero):
    from contratos.models import TipoCorrecao
    c = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob), numero_contrato=numero,
                        tipo_correcao=TipoCorrecao.FIXO)
    c.parcelas.all().delete()
    return c


def _parcela(contrato, vencimento, status=None, numero=1, **extra):
    from financeiro.models import StatusBoleto
    dados = dict(contrato=contrato, data_vencimento=vencimento, numero_parcela=numero,
                 status_boleto=status or StatusBoleto.NAO_GERADO,
                 valor_original=Decimal('1000.00'), valor_atual=Decimal('1000.00'))
    dados.update(extra)
    return ParcelaFactory(**dados)


def _post(cli, body):
    return cli.post(reverse('financeiro:boletos_painel_gerar'), data=json.dumps(body),
                    content_type='application/json')


def _corpo(imob, venc, **extra):
    return dict({'escopo': 'imobiliaria', 'imobiliaria_id': imob.pk, 'quantidade': 1,
                 'incluir_intermediarias': True, 'mes': venc.month, 'ano': venc.year}, **extra)


# =============================================================================
# HU-24 — prévia do lote e revalidação
# =============================================================================

@pytest.mark.django_db
class TestHu24Previa:
    def _cenario(self, imob, conta):
        """8 parcelas no mês: 2 com boleto, 1 paga, 1 bloqueada e 4 a gerar."""
        from financeiro.models import StatusBoleto
        venc = _competencia()
        contratos = [_contrato(imob, f'UX2-{i}') for i in range(8)]
        _parcela(contratos[0], venc, StatusBoleto.GERADO, conta_bancaria=conta)
        _parcela(contratos[1], venc, StatusBoleto.REGISTRADO, conta_bancaria=conta)
        _parcela(contratos[2], venc, pago=True)
        _parcela(contratos[3], venc)                       # bloqueada (ver _bloqueio)
        a_gerar = [_parcela(c, venc) for c in contratos[4:]]
        return venc, a_gerar

    @staticmethod
    def _bloqueio(contrato, numero_parcela, ciclos_aplicados=None):
        if contrato.numero_contrato == 'UX2-3':
            return False, 'Reajuste do ciclo 2 pendente'
        return True, ''

    def test_previa_mostra_exclusoes_valor_conta_e_numero_exato(self, imob_conta, staff):
        from financeiro.models import Parcela, StatusBoleto
        imob, conta = imob_conta
        venc, a_gerar = self._cenario(imob, conta)
        antes = Parcela.objects.filter(status_boleto=StatusBoleto.NAO_GERADO).count()

        with patch(PODE_GERAR, autospec=True, side_effect=self._bloqueio), \
                patch(LOTE) as lote:
            r = _post(staff, _corpo(imob, venc, modo='previa'))
        assert r.status_code == 200
        pv = r.json()['previa']
        assert pv['total_boletos'] == 4
        assert Decimal(pv['valor_total']) == Decimal('4000.00')
        assert pv['exclusoes'] == {
            'parcelas_no_mes': 8, 'ja_geradas': 2, 'pagas': 1, 'bloqueadas': 1, 'sem_conta': 0,
            'conta_inativa': 0,
        }
        assert sorted(pv['itens']) == sorted(f'p{p.pk}' for p in a_gerar)
        # Conta usada (bug 27: a principal da imobiliária) e o tipo de envio
        assert pv['contas'] == [{
            'imobiliaria': 'Imob UX2', 'conta_id': conta.pk,
            'conta': f'{conta.banco_nome} · ag. {conta.agencia} · c/c {conta.conta}',
            'descricao': 'Conta Cobrança', 'tipo': 'arquivo', 'boletos': 4, 'valor': '4000.00',
        }]
        # A prévia não grava nada
        lote.assert_not_called()
        assert Parcela.objects.filter(status_boleto=StatusBoleto.NAO_GERADO).count() == antes

    def test_previa_e_geracao_batem(self, imob_conta, staff):
        imob, conta = imob_conta
        venc, a_gerar = self._cenario(imob, conta)
        with patch(PODE_GERAR, autospec=True, side_effect=self._bloqueio):
            pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
            with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
                r = _post(staff, _corpo(imob, venc, previa={
                    'itens': pv['itens'], 'valor_total': pv['valor_total']}))
        data = r.json()
        assert r.status_code == 200 and data['sucesso']
        assert data['total_gerados'] == pv['total_boletos'] == 4
        assert data['total_bloqueados'] == 1
        gerados = {f"p{b['parcela_id']}" for b in data['boletos']}
        assert gerados == set(pv['itens'])
        lote.assert_called_once()

    def test_situacao_muda_entre_previa_e_confirmacao(self, imob_conta, staff):
        """Cenário funcional: revalida o lote e informa a diferença antes de gerar."""
        from financeiro.models import Parcela, StatusBoleto
        imob, conta = imob_conta
        venc, a_gerar = self._cenario(imob, conta)
        with patch(PODE_GERAR, autospec=True, side_effect=self._bloqueio):
            pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
            paga = a_gerar[0]
            Parcela.objects.filter(pk=paga.pk).update(pago=True)

            with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
                r = _post(staff, _corpo(imob, venc, previa={
                    'itens': pv['itens'], 'valor_total': pv['valor_total']}))
            assert r.status_code == 409
            data = r.json()
            assert data['lote_alterado'] is True and data['sucesso'] is False
            dif = data['diferenca']
            assert (dif['sairam'], dif['entraram']) == (1, 0)
            assert (dif['total_antes'], dif['total_agora']) == (4, 3)
            assert (dif['valor_antes'], dif['valor_agora']) == ('4000.00', '3000.00')
            assert any('foi paga' in d for d in dif['detalhes'])
            assert data['previa']['total_boletos'] == 3
            lote.assert_not_called()
            assert Parcela.objects.filter(
                pk__in=[p.pk for p in a_gerar], status_boleto=StatusBoleto.NAO_GERADO).count() == 4

            # Nova confirmação com a prévia atualizada → gera
            nova = data['previa']
            with patch(LOTE, side_effect=_lote_ok), patch(NOTIFICAR):
                r = _post(staff, _corpo(imob, venc, previa={
                    'itens': nova['itens'], 'valor_total': nova['valor_total']}))
        assert r.status_code == 200 and r.json()['total_gerados'] == 3

    def test_valor_alterado_tambem_bloqueia(self, imob_conta, staff):
        from financeiro.models import Parcela
        imob, conta = imob_conta
        venc = _competencia()
        p = _parcela(_contrato(imob, 'UX2-V'), venc)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        Parcela.objects.filter(pk=p.pk).update(valor_atual=Decimal('1100.00'))
        with patch(LOTE, side_effect=_lote_ok) as lote:
            r = _post(staff, _corpo(imob, venc, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total']}))
        assert r.status_code == 409
        assert r.json()['diferenca']['valor_agora'] == '1100.00'
        lote.assert_not_called()

    def test_imobiliaria_sem_conta_aparece_como_exclusao(self, db, staff):
        imob = ImobiliariaFactory(nome='Sem Conta')
        venc = _competencia()
        _parcela(_contrato(imob, 'UX2-SC'), venc)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        assert pv['total_boletos'] == 0
        assert pv['exclusoes']['sem_conta'] == 1
        assert pv['contas'] == []


    def test_previa_com_competencia_invalida(self, imob_conta, staff):
        imob, _ = imob_conta
        r = _post(staff, {'escopo': 'imobiliaria', 'imobiliaria_id': imob.pk,
                          'modo': 'previa', 'mes': 13, 'ano': 2026})
        assert r.status_code == 400

    def test_previa_de_imobiliaria_fora_do_acesso_vem_vazia(self, imob_conta, db):
        from core.models import AcessoUsuario
        imob, _ = imob_conta
        venc = _competencia()
        _parcela(_contrato(imob, 'UX2-T'), venc)
        outra = ImobiliariaFactory()
        u = User.objects.create_user('ux2_comum', password='x')
        AcessoUsuario.objects.create(usuario=u, contabilidade=outra.contabilidade, imobiliaria=outra)
        cli = Client()
        cli.force_login(u)
        pv = _post(cli, _corpo(imob, venc, modo='previa')).json()['previa']
        assert pv['total_boletos'] == 0 and pv['itens'] == []


# =============================================================================
# RN-11 / bug 27 — cada parcela gerada na sua conta efetiva (parcela → contrato)
# =============================================================================

@pytest.mark.django_db
class TestContaEfetivaNaGeracao:
    def _duas_contas(self, imob, principal):
        """Mesma imobiliária e competência: 2 parcelas na principal, 1 no Itaú."""
        itau = ContaBancariaFactory(imobiliaria=imob, principal=False, banco='341',
                                    descricao='Conta Itaú', cobranca_registrada=True)
        venc = _competencia()
        na_principal = [_parcela(_contrato(imob, f'UX2-D{i}'), venc, conta_bancaria=principal)
                        for i in range(2)]
        p_itau = _parcela(_contrato(imob, 'UX2-DI'), venc, conta_bancaria=itau,
                          valor_atual=Decimal('500.00'))
        return venc, itau, na_principal, p_itau

    def test_duas_contas_mesma_imobiliaria_e_competencia(self, imob_conta, staff):
        imob, principal = imob_conta
        venc, itau, na_principal, p_itau = self._duas_contas(imob, principal)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        por_conta = {c['conta_id']: c for c in pv['contas']}
        assert (por_conta[principal.pk]['boletos'], por_conta[principal.pk]['valor']) == (2, '2000.00')
        assert (por_conta[itau.pk]['boletos'], por_conta[itau.pk]['valor']) == (1, '500.00')
        assert pv['total_boletos'] == 3 and Decimal(pv['valor_total']) == Decimal('2500.00')
        assert pv['contas_itens'][f'p{p_itau.pk}'] == itau.pk
        assert all(pv['contas_itens'][f'p{p.pk}'] == principal.pk for p in na_principal)

    def test_previa_bate_com_o_gerado_por_conta(self, imob_conta, staff):
        imob, principal = imob_conta
        venc, itau, na_principal, p_itau = self._duas_contas(imob, principal)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total'],
                'contas_itens': pv['contas_itens']}))
        data = r.json()
        assert r.status_code == 200 and data['total_gerados'] == pv['total_boletos'] == 3
        pares = lote.call_args.args[0]
        usado = {p.pk: c.pk for p, c in pares}
        assert {f'p{k}': v for k, v in usado.items()} == pv['contas_itens']
        assert usado[p_itau.pk] == itau.pk

    def test_filtro_por_conta(self, imob_conta, staff):
        imob, principal = imob_conta
        venc, itau, na_principal, p_itau = self._duas_contas(imob, principal)
        pv = _post(staff, _corpo(imob, venc, modo='previa', conta_id=itau.pk)).json()['previa']
        assert pv['itens'] == [f'p{p_itau.pk}']
        assert [c['conta_id'] for c in pv['contas']] == [itau.pk]
        assert pv['exclusoes']['outra_conta'] == 2
        with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc, conta_id=itau.pk, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total'],
                'contas_itens': pv['contas_itens']}))
        assert r.json()['total_gerados'] == 1
        assert [(p.pk, c.pk) for p, c in lote.call_args.args[0]] == [(p_itau.pk, itau.pk)]

    def test_filtro_por_conta_de_outra_imobiliaria_da_404(self, imob_conta, db):
        from core.models import AcessoUsuario
        imob, _ = imob_conta
        alheia = ContaBancariaFactory(imobiliaria=ImobiliariaFactory())
        u = User.objects.create_user('ux2_conta_alheia', password='x')
        AcessoUsuario.objects.create(usuario=u, contabilidade=imob.contabilidade, imobiliaria=imob)
        cli = Client()
        cli.force_login(u)
        r = _post(cli, _corpo(imob, _competencia(), modo='previa', conta_id=alheia.pk))
        assert r.status_code == 404

    def test_sem_conta_na_parcela_usa_a_do_contrato(self, imob_conta, staff):
        imob, principal = imob_conta
        do_contrato = ContaBancariaFactory(imobiliaria=imob, principal=False, banco='237')
        venc = _competencia()
        c = _contrato(imob, 'UX2-CC')
        type(c).objects.filter(pk=c.pk).update(conta_bancaria_padrao=do_contrato)
        p = _parcela(c, venc)
        p_sem = _parcela(_contrato(imob, 'UX2-CP'), venc)   # contrato sem conta → principal
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        assert pv['contas_itens'][f'p{p.pk}'] == do_contrato.pk
        assert pv['contas_itens'][f'p{p_sem.pk}'] == principal.pk

    def test_parcela_sem_conta_vai_para_a_exclusao(self, db, staff):
        """Sem conta na parcela nem no contrato: não usa "qualquer conta ativa"."""
        imob = ImobiliariaFactory(nome='Só conta secundária')
        ContaBancariaFactory(imobiliaria=imob, principal=False, ativo=True)
        venc = _competencia()
        _parcela(_contrato(imob, 'UX2-SC2'), venc)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        assert pv['total_boletos'] == 0 and pv['contas'] == []
        assert pv['exclusoes']['sem_conta'] == 1

    def test_conta_inativa_bloqueia_a_geracao(self, imob_conta, staff):
        """D25: conta desativada na parcela ou no contrato não emite boleto."""
        from core.models import ContaBancaria
        imob, principal = imob_conta
        venc, itau, na_principal, p_itau = self._duas_contas(imob, principal)
        ContaBancaria.objects.filter(pk=itau.pk).update(ativo=False)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        assert f'p{p_itau.pk}' not in pv['itens']
        assert pv['exclusoes']['conta_inativa'] == 1
        assert [c['conta_id'] for c in pv['contas']] == [principal.pk]
        with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total'],
                'contas_itens': pv['contas_itens']}))
        assert r.status_code == 200 and r.json()['total_gerados'] == 2
        assert all(c.pk == principal.pk for _p, c in lote.call_args.args[0])

    def test_conta_desativada_depois_da_previa(self, imob_conta, staff):
        from core.models import ContaBancaria
        imob, principal = imob_conta
        venc, itau, _na_principal, p_itau = self._duas_contas(imob, principal)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        ContaBancaria.objects.filter(pk=itau.pk).update(ativo=False)
        with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total'],
                'contas_itens': pv['contas_itens']}))
        assert r.status_code == 409
        assert any('conta bancária foi desativada' in d for d in r.json()['diferenca']['detalhes'])
        lote.assert_not_called()

    def test_revalidacao_considera_a_conta(self, imob_conta, staff):
        from financeiro.models import Parcela
        imob, principal = imob_conta
        venc, itau, _na_principal, p_itau = self._duas_contas(imob, principal)
        pv = _post(staff, _corpo(imob, venc, modo='previa')).json()['previa']
        Parcela.objects.filter(pk=p_itau.pk).update(conta_bancaria=principal)
        with patch(LOTE, side_effect=_lote_ok) as lote, patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc, previa={
                'itens': pv['itens'], 'valor_total': pv['valor_total'],
                'contas_itens': pv['contas_itens']}))
        assert r.status_code == 409
        dif = r.json()['diferenca']
        assert dif['mudaram_conta'] == 1 and (dif['sairam'], dif['entraram']) == (0, 0)
        assert any('mudaram de conta' in d for d in dif['detalhes'])
        lote.assert_not_called()

    def test_lote_multi_recebe_cada_parcela_com_a_sua_conta(self, imob_conta, staff):
        """O /api/boleto/multi agrupa por conta: um lote (PDF) por conta."""
        from financeiro.services.boleto_service import BoletoService
        imob, principal = imob_conta
        venc, itau, na_principal, p_itau = self._duas_contas(imob, principal)
        vistos = []

        def _grupos(self_svc, pares, *a, **kw):
            vistos.extend((p.pk, c.pk) for p, c in pares)
            return _lote_ok(pares)

        with patch.object(BoletoService, 'gerar_boletos_lote', autospec=True, side_effect=_grupos), \
                patch(NOTIFICAR):
            r = _post(staff, _corpo(imob, venc))
        assert r.json()['total_gerados'] == 3
        assert dict(vistos)[p_itau.pk] == itau.pk
        assert {dict(vistos)[p.pk] for p in na_principal} == {principal.pk}


# =============================================================================
# HU-23 — estados do arquivo e confirmação pela resposta do banco
# =============================================================================

def _remessa(conta, parcelas, status):
    arq = ArquivoRemessaFactory(conta_bancaria=conta, status=status,
                                quantidade_boletos=len(parcelas))
    for p in parcelas:
        ItemRemessaFactory(arquivo_remessa=arq, parcela=p, nosso_numero=p.nosso_numero or str(p.pk))
    return arq


def _resposta(conta, parcela, tipo, codigo):
    from financeiro.models import ArquivoRetorno, ItemRetorno
    ret = ArquivoRetorno.objects.create(conta_bancaria=conta, nome_arquivo='r.ret')
    item = ItemRetorno.objects.create(
        arquivo_retorno=ret, parcela=parcela, nosso_numero=str(parcela.pk),
        codigo_ocorrencia=codigo, tipo_ocorrencia=tipo, descricao_ocorrencia=tipo,
        valor_titulo=Decimal('1000.00'), valor_pago=Decimal('1000.00'))
    assert item.processar_baixa()
    return item


@pytest.mark.django_db
class TestHu23ConfirmacaoDoArquivo:
    def _enviado(self, imob, conta, n=2):
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        venc = _competencia()
        ps = [_parcela(_contrato(imob, f'UX2-R{i}'), venc, StatusBoleto.REGISTRADO,
                       conta_bancaria=conta) for i in range(n)]
        return venc, ps, _remessa(conta, ps, StatusArquivoRemessa.ENVIADO)

    def test_entrada_e_recusa_confirmam_a_remessa(self, imob_conta):
        from financeiro.models import StatusArquivoRemessa
        imob, conta = imob_conta
        _venc, ps, arq = self._enviado(imob, conta)
        assert arq.estado_ui == 'ENVIADO'

        _resposta(conta, ps[0], 'ENTRADA', '02')
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRemessa.ENVIADO
        assert arq.confirmacao == (1, 2)
        assert arq.estado_ui == 'PARCIAL'

        _resposta(conta, ps[1], 'REJEICAO', '03')
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRemessa.PROCESSADO
        assert arq.confirmacao == (2, 2)
        assert arq.estado_ui == 'PROCESSADO'

    def test_pagamento_sem_entrada_nao_confirma(self, imob_conta):
        """Leitura conservadora: só entrada confirmada ou recusa contam."""
        from financeiro.models import StatusArquivoRemessa
        imob, conta = imob_conta
        _venc, ps, arq = self._enviado(imob, conta, n=1)
        _resposta(conta, ps[0], 'LIQUIDACAO', '06')
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRemessa.ENVIADO

    def test_resposta_antes_da_marcacao_confirma_ao_marcar_e_audita(self, imob_conta, staff):
        from core.models import LogAuditoria
        from core.hashids_utils import encode_id
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        imob, conta = imob_conta
        venc = _competencia()
        p = _parcela(_contrato(imob, 'UX2-M'), venc, StatusBoleto.REGISTRADO, conta_bancaria=conta)
        arq = _remessa(conta, [p], StatusArquivoRemessa.GERADO)
        _resposta(conta, p, 'ENTRADA', '02')
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRemessa.GERADO   # enviado é manual

        r = staff.post(reverse('financeiro:marcar_remessa_enviada', kwargs={'hid': encode_id(arq.pk)}))
        assert r.status_code == 200 and r.json()['sucesso']
        arq.refresh_from_db()
        assert arq.status == StatusArquivoRemessa.PROCESSADO
        log = LogAuditoria.objects.get(acao='REMESSA_ENVIADA', entidade_pk=arq.pk)
        assert log.usuario == staff.user
        assert arq.nome_arquivo in log.descricao

    def test_painel_mostra_estado_parcial(self, imob_conta, staff):
        imob, conta = imob_conta
        venc, ps, arq = self._enviado(imob, conta)
        _resposta(conta, ps[0], 'ENTRADA', '02')
        html = staff.get(reverse('financeiro:remessa_painel'),
                         {'mes': venc.month, 'ano': venc.year}).content.decode()
        assert 'Parcialmente confirmado (1 de 2)' in html

    def test_tres_contas_localiza_a_que_tem_tres_recusas(self, imob_conta, staff):
        """Aceite de UX: em três contas, localizar a que tem três rejeições."""
        from financeiro.models import ItemRemessa, StatusArquivoRemessa, StatusBoleto
        imob, conta_a = imob_conta
        conta_b = ContaBancariaFactory(imobiliaria=imob, principal=False, banco='341',
                                       descricao='Conta Itaú', cobranca_registrada=True)
        conta_c = ContaBancariaFactory(imobiliaria=imob, principal=False, banco='237',
                                       descricao='Conta Bradesco', cobranca_registrada=True)
        venc = _competencia()
        for i, conta in enumerate([conta_a, conta_b, conta_c]):
            ps = [_parcela(_contrato(imob, f'UX2-3C{i}{j}'), venc, StatusBoleto.REGISTRADO,
                           conta_bancaria=conta) for j in range(3)]
            arq = _remessa(conta, ps, StatusArquivoRemessa.ENVIADO)
            if conta == conta_b:
                arq.itens.update(status=ItemRemessa.Status.REJEITADO, processado=True)

        r = staff.get(reverse('financeiro:remessa_painel'), {'mes': venc.month, 'ano': venc.year})
        linhas = {c['conta'].pk: c for c in r.context['contas_situacao']}
        assert linhas[conta_b.pk]['recusados'] == 3
        assert linhas[conta_a.pk]['recusados'] == 0 and linhas[conta_c.pk]['recusados'] == 0
        assert linhas[conta_a.pk]['arquivos_aguardando'] == 1   # demais preservadas
        html = r.content.decode()
        assert 'id="buscaConta"' in html
        assert 'data-busca="Conta Itaú' in html
        assert '3 título(s) recusado(s) pelo banco' in html


# =============================================================================
# HU-25 — continuar cobrança e progresso por conta
# =============================================================================

@pytest.mark.django_db
class TestHu25Continuar:
    def _estado(self, cli, imob, venc):
        r = cli.get(reverse('financeiro:api_cobranca_estado'),
                    {'imobiliaria': imob.pk, 'mes': venc.month, 'ano': venc.year})
        assert r.status_code == 200
        return r.json()['estado']

    def test_retoma_a_etapa_pendente(self, imob_conta, staff):
        from financeiro.models import Parcela, StatusArquivoRemessa, StatusBoleto
        imob, conta = imob_conta
        venc = _competencia()
        p = _parcela(_contrato(imob, 'UX2-H'), venc)
        q = f'imobiliaria={imob.pk}&mes={venc.month}&ano={venc.year}'

        e = self._estado(staff, imob, venc)
        assert e['proximo'] == 1
        assert e['proximo_url'] == f"{reverse('financeiro:boletos_painel')}?{q}"

        Parcela.objects.filter(pk=p.pk).update(status_boleto=StatusBoleto.GERADO,
                                               conta_bancaria=conta, nosso_numero='77')
        e = self._estado(staff, imob, venc)
        assert e['proximo'] == 2 and 'Gerar 1 arquivo' in e['proxima_tarefa']
        assert e['proximo_url'] == f"{reverse('financeiro:remessa_painel')}?{q}"

        Parcela.objects.filter(pk=p.pk).update(status_boleto=StatusBoleto.REGISTRADO)
        p.refresh_from_db()
        arq = _remessa(conta, [p], StatusArquivoRemessa.GERADO)
        e = self._estado(staff, imob, venc)
        assert e['proximo'] == 2 and 'Enviar ao banco 1 arquivo' in e['proxima_tarefa']

        arq.marcar_enviado()
        e = self._estado(staff, imob, venc)
        assert e['proximo'] == 3 and e['passo3'] == 'pendente'
        assert e['proximo_url'] == f"{reverse('financeiro:retorno_painel')}?{q}"
        assert e['contas_exigem_resposta'] == 1

        _resposta(conta, p, 'ENTRADA', '02')
        e = self._estado(staff, imob, venc)
        assert e['passo3'] == 'concluido' and e['ciclo_concluido']
        assert e['proximo'] == 4
        assert e['proximo_url'] == f"{reverse('financeiro:painel_conciliacao_saude')}?{q}"

    def test_conta_api_e_conta_arquivo_no_mesmo_mes(self, imob_conta, staff):
        """Cenário funcional: só a conta por arquivo exige a resposta do banco."""
        from financeiro.models import StatusArquivoRemessa, StatusBoleto
        imob, conta = imob_conta
        api = ContaBancariaFactory(imobiliaria=imob, principal=False, banco='336',
                                   provider='c6', descricao='Conta C6')
        venc = _competencia()
        p_cnab = _parcela(_contrato(imob, 'UX2-A1'), venc, StatusBoleto.REGISTRADO,
                          conta_bancaria=conta)
        _parcela(_contrato(imob, 'UX2-A2'), venc, StatusBoleto.REGISTRADO, conta_bancaria=api)
        _remessa(conta, [p_cnab], StatusArquivoRemessa.ENVIADO)

        e = self._estado(staff, imob, venc)
        contas = {c['conta_id']: c for c in e['contas']}
        assert contas[conta.pk]['tipo'] == 'arquivo'
        assert contas[conta.pk]['passo'] == 3
        assert contas[conta.pk]['etapa'] == 'Importar a resposta do banco'
        assert contas[api.pk]['tipo'] == 'api'
        assert contas[api.pk]['passo'] is None
        assert 'automática' in contas[api.pk]['etapa']
        assert e['contas_exigem_resposta'] == 1
        assert e['a_conciliar_arquivos'] == 1 and e['a_conciliar_api'] == 1

        html = staff.get(reverse('financeiro:cobranca_hub'),
                         {'imobiliaria': imob.pk, 'mes': venc.month, 'ano': venc.year}).content.decode()
        assert 'Continuar cobrança do mês' in html
        assert 'Progresso por conta' in html
        assert 'Integrada por API' in html and 'Envio por arquivo' in html
