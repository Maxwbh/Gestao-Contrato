"""
Comprovante recebido pelo WhatsApp (C-11, HU-19).

O registro do comprovante é um aviso interno: fica na fila de revisão
(ComprovantePendenteAdmin) até ser confirmado/cancelado e não é despachado
pela fila de envio ao WhatsApp do próprio comprador. O aviso à equipe vai ao
e-mail da imobiliária do contrato, como os demais avisos internos do bot.
"""
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.core import mail

from notificacoes.admin import ComprovantePendenteAdmin
from notificacoes.models import ComprovantePendente, Notificacao, StatusNotificacao
from notificacoes.whatsapp_bot import WhatsAppBotService
from tests.fixtures.factories import ContratoFactory, ParcelaFactory

NUMERO_COMPRADOR = '5531999990001'


@pytest.fixture
def comprovante(db):
    contrato = ContratoFactory()
    imob = contrato.imobiliaria
    imob.email = 'equipe@imobiliaria.com.br'
    imob.save()
    parcela = ParcelaFactory(contrato=contrato)
    sessao = MagicMock()
    sessao.numero_whatsapp = NUMERO_COMPRADOR
    sessao.comprador = contrato.comprador
    with patch.object(WhatsAppBotService, '_responder'), \
            patch.object(WhatsAppBotService, '_set_estado'):
        WhatsAppBotService()._registrar_comprovante(sessao, parcela.pk, MagicMock())
    return Notificacao.objects.get(parcela=parcela)


def _fila_de_revisao(rf, superuser):
    request = rf.get('/')
    request.user = superuser
    return ComprovantePendenteAdmin(ComprovantePendente, AdminSite()).get_queryset(request)


@pytest.mark.django_db
class TestComprovanteWhatsApp:
    def test_aviso_vai_para_a_imobiliaria(self, comprovante):
        destinos = [d for m in mail.outbox for d in m.to]
        assert destinos == ['equipe@imobiliaria.com.br']

    def test_fila_de_envio_nao_manda_o_aviso_ao_comprador(self, comprovante):
        from core.tasks import processar_fila_notificacoes
        with patch('notificacoes.services.ServicoWhatsApp.enviar') as wa, \
                patch('notificacoes.services.ServicoEmail.enviar') as em, \
                patch('notificacoes.services.ServicoSMS.enviar') as sms:
            processar_fila_notificacoes()
        wa.assert_not_called()
        em.assert_not_called()
        sms.assert_not_called()

    def test_comprovante_continua_na_fila_de_revisao(self, comprovante, rf, superuser):
        from core.tasks import processar_fila_notificacoes
        with patch('notificacoes.services.ServicoWhatsApp.enviar'):
            processar_fila_notificacoes()
        comprovante.refresh_from_db()
        assert comprovante.status == StatusNotificacao.PENDENTE
        assert comprovante in _fila_de_revisao(rf, superuser)

    def test_task_celery_tambem_nao_despacha(self, comprovante, rf, superuser):
        from notificacoes.tasks import processar_notificacoes_pendentes
        with patch('notificacoes.tasks.enviar_notificacao') as enviar:
            processar_notificacoes_pendentes()
        enviar.assert_not_called()
        comprovante.refresh_from_db()
        assert comprovante.status == StatusNotificacao.PENDENTE
        assert comprovante in _fila_de_revisao(rf, superuser)

    def test_confirmar_tira_da_fila_de_revisao(self, comprovante, rf, superuser):
        admin = ComprovantePendenteAdmin(ComprovantePendente, AdminSite())
        request = rf.post('/')
        request.user = superuser
        with patch.object(admin, 'message_user'):
            admin.marcar_confirmado(request, _fila_de_revisao(rf, superuser))
        assert comprovante not in _fila_de_revisao(rf, superuser)

    def test_outras_pendentes_continuam_sendo_enviadas(self, comprovante, notificacao_factory):
        from core.tasks import processar_fila_notificacoes
        outra = notificacao_factory(destinatario='comprador@exemplo.com.br')
        with patch('notificacoes.services.ServicoEmail.enviar') as em:
            processar_fila_notificacoes()
        em.assert_called_once()
        outra.refresh_from_db()
        assert outra.status == StatusNotificacao.ENVIADA
