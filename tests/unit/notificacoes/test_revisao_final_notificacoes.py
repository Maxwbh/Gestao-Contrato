"""
Revisão final — notificações:

- régua: a estimativa conta como já notificada a parcela com notificação
  BLOQUEADA (mesma deduplicação D27 de core/tasks.py);
- atendimento WhatsApp: mensagem do comprador não é anexada a um atendimento
  encerrado no meio do caminho; ela segue para o robô.
"""
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone

from notificacoes import atendimento_whatsapp as svc
from notificacoes import regua
from notificacoes.models import (
    AtendimentoWhatsApp, MensagemAtendimentoWhatsApp, Notificacao, SituacaoAtendimento,
    StatusNotificacao, TipoNotificacao,
)
from tests.unit.notificacoes.test_d35_atendimento_whatsapp import Base
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImovelFactory, ParcelaFactory,
)


@pytest.mark.django_db
def test_estimativa_conta_bloqueada_como_ja_notificada(settings):
    settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
    acesso = AcessoUsuarioFactory()
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=acesso.imobiliaria))
    contrato.comprador.email = 'recebe@exemplo.com'
    contrato.comprador.notificar_email = True
    contrato.comprador.save()
    parcela = ParcelaFactory(contrato=contrato,
                             data_vencimento=timezone.localdate() + timedelta(days=5))
    item = regua.item_por_chave('padrao-antes')
    Notificacao.objects.create(
        parcela=parcela, tipo=TipoNotificacao.EMAIL, destinatario='recebe@exemplo.com',
        assunto=f'{item.prefixo} teste', mensagem='x', status=StatusNotificacao.BLOQUEADA,
        data_agendamento=timezone.now(),
    )
    est = regua.estimar(item, acesso.usuario)
    assert est['ja_notificadas'] == 1
    assert est['destinatarios'] == 0


class TestMensagemEmAtendimentoEncerrado(Base):
    def test_registrar_em_atendimento_encerrado_devolve_false(self):
        at = self.abrir()
        AtendimentoWhatsApp.objects.filter(pk=at.pk).update(
            situacao=SituacaoAtendimento.ENCERRADO)
        self.assertFalse(svc.registrar_mensagem(at, 'oi'))
        self.assertFalse(MensagemAtendimentoWhatsApp.objects.exists())

    def test_registrar_em_atendimento_aberto(self):
        at = self.abrir()
        self.assertTrue(svc.registrar_mensagem(at, 'oi'))
        self.assertEqual(list(at.mensagens.values_list('texto', flat=True)), ['oi'])

    def test_encerrado_no_meio_cai_no_robo(self):
        """O atendimento é achado aberto e encerrado antes do registro da mensagem."""
        self.enviar('oi')
        at = self.abrir()
        original = svc.atendimento_aberto

        def achar_e_encerrar(*a, **kw):
            achado = original(*a, **kw)
            if achado is not None:
                AtendimentoWhatsApp.objects.filter(pk=achado.pk).update(
                    situacao=SituacaoAtendimento.ENCERRADO)
            return achado

        with patch.object(svc, 'atendimento_aberto', side_effect=achar_e_encerrar):
            respostas = self.enviar('menu')
        self.assertTrue(respostas)  # o robô respondeu
        self.assertFalse(MensagemAtendimentoWhatsApp.objects.filter(atendimento=at).exists())
