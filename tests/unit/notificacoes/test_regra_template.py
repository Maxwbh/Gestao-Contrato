"""
HU-20 — envio de notificações usando template.

TemplateNotificacao.renderizar() devolve 4 valores (assunto, corpo, html,
whatsapp). Os chamadores desempacotavam 3, o que levantava ValueError: a
régua com template nunca enviava e o lembrete de vencimento com template
não era criado.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest

from notificacoes.models import TipoGatilho, TipoNotificacao
from tests.fixtures.factories import (
    ParcelaFactory, RegraNotificacaoFactory, TemplateNotificacaoFactory,
)


class _Resultado:
    def __init__(self):
        self.items_processed = 0
        self.messages, self.errors = [], []

    def add_message(self, m):
        self.messages.append(m)

    def add_error(self, e):
        self.errors.append(e)


def _parcela_em(dias):
    p = ParcelaFactory(data_vencimento=date.today() + timedelta(days=dias))
    comprador = p.contrato.comprador
    comprador.email = 'comprador@exemplo.com.br'
    comprador.celular = '(31) 99999-0000'
    comprador.notificar_email = True
    comprador.notificar_whatsapp = True
    comprador.save()
    return p


@pytest.mark.django_db
class TestRegraComTemplate:

    @patch('core.tasks._enviar_pelo_canal')
    def test_regra_email_usa_template(self, enviar):
        from core.tasks import _processar_regra
        parcela = _parcela_em(3)
        template = TemplateNotificacaoFactory(
            assunto='Lembrete do contrato %%NUMEROCONTRATO%%',
            corpo='Olá %%NOMECOMPRADOR%%, a parcela %%NUMEROPARCELA%% vence em %%DATAVENCIMENTO%%.',
        )
        regra = RegraNotificacaoFactory(
            tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO, dias_offset=3,
            tipo_notificacao=TipoNotificacao.EMAIL, template=template,
        )
        resultado = _Resultado()

        _processar_regra(regra, resultado)

        assert resultado.errors == []
        assert resultado.items_processed == 1
        enviar.assert_called_once()
        _, destinatario, assunto, mensagem = enviar.call_args.args
        assert destinatario == 'comprador@exemplo.com.br'
        assert assunto == f'[REGRA-{regra.id}] Lembrete do contrato {parcela.contrato.numero_contrato}'
        assert mensagem.startswith(f'Olá {parcela.contrato.comprador.nome}, a parcela {parcela.numero_parcela}')

    @patch('core.tasks._enviar_pelo_canal')
    def test_regra_whatsapp_prefere_corpo_whatsapp(self, enviar):
        from core.tasks import _processar_regra
        _parcela_em(5)
        template = TemplateNotificacaoFactory(
            tipo=TipoNotificacao.WHATSAPP,
            corpo='Texto genérico',
            corpo_whatsapp='Parcela %%NUMEROPARCELA%% vence em %%DATAVENCIMENTO%%',
        )
        regra = RegraNotificacaoFactory(
            tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO, dias_offset=5,
            tipo_notificacao=TipoNotificacao.WHATSAPP, template=template,
        )
        resultado = _Resultado()

        _processar_regra(regra, resultado)

        assert resultado.errors == []
        mensagem = enviar.call_args.args[3]
        assert mensagem.startswith('Parcela ')
        assert 'Texto genérico' not in mensagem


@pytest.mark.django_db
class TestLembreteVencimentoComTemplate:

    def test_prepara_notificacao_com_template(self):
        from notificacoes.tasks import _preparar_notificacao_vencimento
        parcela = _parcela_em(3)
        template = TemplateNotificacaoFactory(
            assunto='Vence em %%vencimento%%',
            corpo='Olá %%comprador%%',
        )

        notif = _preparar_notificacao_vencimento(parcela, TipoNotificacao.EMAIL, template)

        assert notif is not None
        assert notif.assunto == f'Vence em {parcela.data_vencimento:%d/%m/%Y}'
        assert notif.mensagem == f'Olá {parcela.contrato.comprador.nome}'
