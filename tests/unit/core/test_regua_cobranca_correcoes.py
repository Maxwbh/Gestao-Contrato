"""
Correções da régua de cobrança (revisão de UX, entrega 4).

1. Parcela de contrato CANCELADO (D09), SUSPENSO ou QUITADO não recebe
   cobrança, na régua configurada, nos padrões e na task Celery.
3. Os dias dos padrões (antes/depois do vencimento) vêm da configuração
   gravada na tela (ParametroSistema), com ``settings`` como padrão.
4. Com o modo de teste (D01) sem destinatário, o envio bloqueado é registrado
   uma vez por parcela/regra/canal/dia, como um envio normal.
"""
from datetime import date, timedelta

import pytest

from contratos.models import StatusContrato
from notificacoes.models import (
    Notificacao, StatusNotificacao, TipoGatilho, TipoNotificacao,
)
from tests.fixtures.factories import (
    ContratoFactory, ParcelaFactory, RegraNotificacaoFactory,
)


def _parcela(vencimento, status=StatusContrato.ATIVO):
    contrato = ContratoFactory(status=status)
    comprador = contrato.comprador
    comprador.email = 'comprador@exemplo.com.br'
    comprador.notificar_email = True
    comprador.save()
    return ParcelaFactory(contrato=contrato, data_vencimento=vencimento)


def _rodar_regra(regra):
    from core.tasks import TaskResult, _processar_regra
    _processar_regra(regra, TaskResult('t'))


@pytest.fixture
def sem_parametros(db):
    from core.models import ParametroSistema
    from core.parametros import invalidar_cache
    ParametroSistema.objects.filter(chave__startswith='NOTIFICACAO_DIAS_').delete()
    invalidar_cache()
    yield
    invalidar_cache()


def _gravar_parametro(chave, valor, tipo='str'):
    """Como a tela de configurações grava (api_parametros_salvar_grupo)."""
    from core.models import ParametroSistema
    from core.parametros import invalidar_cache
    ParametroSistema.objects.update_or_create(
        chave=chave, defaults={'valor': valor, 'tipo': tipo, 'grupo': 'notificacao'},
    )
    invalidar_cache()


# =============================================================================
# 1. Contrato cancelado não é cobrado
# =============================================================================

@pytest.mark.django_db
class TestContratoCanceladoNaoCobrado:
    @pytest.mark.parametrize('gatilho, deslocamento', [
        (TipoGatilho.ANTES_VENCIMENTO, 3),
        (TipoGatilho.APOS_VENCIMENTO, -3),
    ])
    def test_regra_configurada(self, gatilho, deslocamento):
        regra = RegraNotificacaoFactory(tipo_gatilho=gatilho, dias_offset=3)
        venc = date.today() + timedelta(days=deslocamento)
        cancelada = _parcela(venc, StatusContrato.CANCELADO)
        ativa = _parcela(venc)

        _rodar_regra(regra)

        assert not Notificacao.objects.filter(parcela=cancelada).exists()
        assert Notificacao.objects.filter(parcela=ativa).count() == 1

    def test_padrao_vencimento(self, settings, sem_parametros):
        from core.tasks import enviar_notificacoes_sync
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        venc = date.today() + timedelta(days=5)
        cancelada = _parcela(venc, StatusContrato.CANCELADO)
        ativa = _parcela(venc)

        enviar_notificacoes_sync()

        assert not Notificacao.objects.filter(parcela=cancelada).exists()
        assert Notificacao.objects.filter(parcela=ativa).count() == 1

    def test_padrao_inadimplencia(self, settings, sem_parametros):
        from core.tasks import enviar_inadimplentes_sync
        settings.NOTIFICACAO_DIAS_INADIMPLENCIA = 3
        venc = date.today() - timedelta(days=3)
        cancelada = _parcela(venc, StatusContrato.CANCELADO)
        ativa = _parcela(venc)

        enviar_inadimplentes_sync()

        assert not Notificacao.objects.filter(parcela=cancelada).exists()
        assert Notificacao.objects.filter(parcela=ativa).count() == 1

    def test_task_celery_de_vencimento(self, settings, sem_parametros):
        from notificacoes.tasks import enviar_notificacoes_vencimento
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        venc = date.today() + timedelta(days=2)
        cancelada = _parcela(venc, StatusContrato.CANCELADO)
        ativa = _parcela(venc)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr('notificacoes.tasks.processar_notificacoes_pendentes.delay',
                       lambda *a, **k: None)
            enviar_notificacoes_vencimento()

        assert not Notificacao.objects.filter(parcela=cancelada).exists()
        assert Notificacao.objects.filter(parcela=ativa).exists()

    @pytest.mark.parametrize('status', [StatusContrato.SUSPENSO, StatusContrato.QUITADO])
    def test_suspenso_e_quitado_tambem_nao_sao_cobrados(self, status):
        """Decisão do responsável: suspenso e quitado também saem da cobrança."""
        regra = RegraNotificacaoFactory(dias_offset=3)
        venc = date.today() + timedelta(days=3)
        parcela = _parcela(venc, status)
        ativa = _parcela(venc)

        _rodar_regra(regra)

        assert not Notificacao.objects.filter(parcela=parcela).exists()
        assert Notificacao.objects.filter(parcela=ativa).count() == 1

    @pytest.mark.parametrize('status', [StatusContrato.SUSPENSO, StatusContrato.QUITADO])
    def test_task_celery_ignora_suspenso_e_quitado(self, status, settings, sem_parametros):
        from notificacoes.tasks import enviar_notificacoes_vencimento
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        parcela = _parcela(date.today() + timedelta(days=2), status)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr('notificacoes.tasks.processar_notificacoes_pendentes.delay',
                       lambda *a, **k: None)
            enviar_notificacoes_vencimento()

        assert not Notificacao.objects.filter(parcela=parcela).exists()


# =============================================================================
# 3. Dias dos padrões vêm da configuração gravada
# =============================================================================

@pytest.mark.django_db
class TestDiasDaConfiguracao:
    def test_vencimento_usa_dias_gravados(self, settings, sem_parametros):
        from core.tasks import enviar_notificacoes_sync
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        _gravar_parametro('NOTIFICACAO_DIAS_ANTECEDENCIA', '7')
        em_7 = _parcela(date.today() + timedelta(days=7))
        em_5 = _parcela(date.today() + timedelta(days=5))

        enviar_notificacoes_sync()

        assert Notificacao.objects.filter(parcela=em_7).count() == 1
        assert not Notificacao.objects.filter(parcela=em_5).exists()

    def test_inadimplencia_usa_dias_gravados(self, settings, sem_parametros):
        from core.tasks import enviar_inadimplentes_sync
        settings.NOTIFICACAO_DIAS_INADIMPLENCIA = 3
        _gravar_parametro('NOTIFICACAO_DIAS_INADIMPLENCIA', '10', tipo='int')
        ha_10 = _parcela(date.today() - timedelta(days=10))
        ha_3 = _parcela(date.today() - timedelta(days=3))

        enviar_inadimplentes_sync()

        assert Notificacao.objects.filter(parcela=ha_10).count() == 1
        assert not Notificacao.objects.filter(parcela=ha_3).exists()

    def test_sem_configuracao_usa_settings(self, settings, sem_parametros):
        from core.tasks import enviar_notificacoes_sync
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 4
        em_4 = _parcela(date.today() + timedelta(days=4))

        enviar_notificacoes_sync()

        assert Notificacao.objects.filter(parcela=em_4).count() == 1

    def test_valor_invalido_usa_settings(self, settings, sem_parametros):
        from core.tasks import enviar_notificacoes_sync
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 4
        _gravar_parametro('NOTIFICACAO_DIAS_ANTECEDENCIA', 'abc')
        em_4 = _parcela(date.today() + timedelta(days=4))

        enviar_notificacoes_sync()

        assert Notificacao.objects.filter(parcela=em_4).count() == 1

    def test_task_celery_usa_dias_gravados(self, settings, sem_parametros):
        from notificacoes.tasks import enviar_notificacoes_vencimento
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 2
        _gravar_parametro('NOTIFICACAO_DIAS_ANTECEDENCIA', '6')
        em_6 = _parcela(date.today() + timedelta(days=6))

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr('notificacoes.tasks.processar_notificacoes_pendentes.delay',
                       lambda *a, **k: None)
            enviar_notificacoes_vencimento()

        assert Notificacao.objects.filter(parcela=em_6).exists()


# =============================================================================
# 4. Modo de teste: bloqueio registrado uma vez por dia
# =============================================================================

@pytest.fixture
def modo_teste_sem_destino(settings):
    settings.TEST_MODE = True
    settings.TEST_RECIPIENT_EMAIL = ''
    settings.TEST_RECIPIENT_PHONE = ''
    return settings


@pytest.mark.django_db
class TestBloqueioRegistradoUmaVez:
    def test_regra_reprocessada_no_mesmo_dia(self, modo_teste_sem_destino):
        regra = RegraNotificacaoFactory(dias_offset=3, tipo_notificacao=TipoNotificacao.EMAIL)
        parcela = _parcela(date.today() + timedelta(days=3))

        _rodar_regra(regra)
        _rodar_regra(regra)

        notifs = Notificacao.objects.filter(parcela=parcela)
        assert notifs.count() == 1
        assert notifs.get().status == StatusNotificacao.BLOQUEADA

    def test_padrao_vencimento_reprocessado(self, modo_teste_sem_destino, sem_parametros):
        from core.tasks import enviar_notificacoes_sync
        modo_teste_sem_destino.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        parcela = _parcela(date.today() + timedelta(days=5))

        enviar_notificacoes_sync()
        enviar_notificacoes_sync()

        notifs = Notificacao.objects.filter(parcela=parcela)
        assert notifs.count() == 1
        assert notifs.get().status == StatusNotificacao.BLOQUEADA

    def test_padrao_inadimplencia_reprocessado(self, modo_teste_sem_destino, sem_parametros):
        from core.tasks import enviar_inadimplentes_sync
        modo_teste_sem_destino.NOTIFICACAO_DIAS_INADIMPLENCIA = 3
        parcela = _parcela(date.today() - timedelta(days=3))

        enviar_inadimplentes_sync()
        enviar_inadimplentes_sync()

        notifs = Notificacao.objects.filter(parcela=parcela)
        assert notifs.count() == 1
        assert notifs.get().status == StatusNotificacao.BLOQUEADA

    def test_cada_canal_registra_uma_vez(self, modo_teste_sem_destino):
        """Dedup é por regra/canal: o outro canal no mesmo dia registra à parte."""
        venc = date.today() + timedelta(days=3)
        r_email = RegraNotificacaoFactory(dias_offset=3, tipo_notificacao=TipoNotificacao.EMAIL)
        r_wa = RegraNotificacaoFactory(dias_offset=3, tipo_notificacao=TipoNotificacao.WHATSAPP)
        parcela = _parcela(venc)
        comprador = parcela.contrato.comprador
        comprador.celular = '(31) 99876-1234'
        comprador.notificar_whatsapp = True
        comprador.save()

        for _ in range(2):
            _rodar_regra(r_email)
            _rodar_regra(r_wa)

        notifs = Notificacao.objects.filter(parcela=parcela)
        assert sorted(notifs.values_list('tipo', flat=True)) == [
            TipoNotificacao.EMAIL, TipoNotificacao.WHATSAPP,
        ]
        assert set(notifs.values_list('status', flat=True)) == {StatusNotificacao.BLOQUEADA}

    def test_erro_comum_continua_sendo_tentado_de_novo(self, sem_parametros):
        """Falha que não é do modo de teste segue liberando nova tentativa (como hoje)."""
        from unittest.mock import patch
        regra = RegraNotificacaoFactory(dias_offset=3)
        parcela = _parcela(date.today() + timedelta(days=3))

        with patch('core.tasks._enviar_pelo_canal', side_effect=RuntimeError('smtp fora')):
            _rodar_regra(regra)
            _rodar_regra(regra)

        assert Notificacao.objects.filter(
            parcela=parcela, status=StatusNotificacao.ERRO).count() == 2
