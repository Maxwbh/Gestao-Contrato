"""
D18 (HU-20) — a notificação grava a organização responsável na criação e o
escopo de visualização segue a origem:

| Origem                  | Quem vê                                  |
|-------------------------|------------------------------------------|
| Parcela / Contrato      | imobiliária do contrato                  |
| Comprador               | organização responsável pelo envio       |
| Imobiliária             | usuários da imobiliária                  |
| Contabilidade           | usuários da contabilidade                |
| Sistema / sem vínculo   | só o administrador global                |
"""
from unittest.mock import MagicMock, patch

import pytest
from django.urls import reverse

from notificacoes.models import (
    Notificacao, OrigemNotificacao, StatusNotificacao, TipoNotificacao,
)
from notificacoes.organizacao import preencher_organizacao_historico
from tests.fixtures.factories import (
    AcessoUsuarioFactory, CompradorFactory, ContabilidadeFactory, ContratoFactory,
    ImobiliariaFactory, ImovelFactory, NotificacaoFactory, ParcelaFactory,
    SuperUserFactory, UserFactory,
)


def _parcela(imob, **kwargs):
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob), **kwargs)
    return ParcelaFactory(contrato=contrato)


@pytest.fixture
def cenario(db):
    """Usuário com acesso à imobiliária A (contabilidade C1)."""
    acesso = AcessoUsuarioFactory()
    imob_a = acesso.imobiliaria
    contab_1 = acesso.contabilidade
    imob_b_mesma_contab = ImobiliariaFactory(contabilidade=contab_1)
    imob_x = ImobiliariaFactory()  # outra contabilidade
    return {
        'usuario': acesso.usuario,
        'imob_a': imob_a,
        'contab_1': contab_1,
        'imob_b': imob_b_mesma_contab,
        'imob_x': imob_x,
    }


def _visiveis(user):
    return set(Notificacao.objects.visiveis_para(user))


# ---------------------------------------------------------------------------
# Preenchimento na criação
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestPreenchimentoNaCriacao:
    def test_parcela_grava_imobiliaria_e_contabilidade_do_contrato(self, cenario):
        parcela = _parcela(cenario['imob_a'])
        n = NotificacaoFactory(parcela=parcela)
        assert n.origem == OrigemNotificacao.PARCELA
        assert n.imobiliaria == cenario['imob_a']
        assert n.contabilidade == cenario['contab_1']

    def test_contrato_sem_parcela_com_imobiliaria_informada(self, cenario):
        contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=cenario['imob_a']))
        n = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTRATO,
                               imobiliaria=contrato.imobiliaria)
        assert n.contabilidade == cenario['contab_1']

    def test_comprador_com_contexto_de_parcela_usa_imobiliaria_do_contrato(self, cenario):
        n = NotificacaoFactory(parcela=_parcela(cenario['imob_a']),
                               origem=OrigemNotificacao.COMPRADOR)
        assert n.origem == OrigemNotificacao.COMPRADOR
        assert n.imobiliaria == cenario['imob_a']

    def test_comprador_sem_contexto_fica_sem_organizacao(self, db):
        n = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.COMPRADOR)
        assert n.imobiliaria is None and n.contabilidade is None

    def test_contabilidade_nao_herda_imobiliaria(self, cenario):
        n = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTABILIDADE,
                               contabilidade=cenario['contab_1'])
        assert n.imobiliaria is None
        assert n.contabilidade == cenario['contab_1']

    def test_sistema_nunca_tem_organizacao(self, cenario):
        n = NotificacaoFactory(parcela=_parcela(cenario['imob_a']),
                               origem=OrigemNotificacao.SISTEMA,
                               imobiliaria=cenario['imob_a'])
        assert n.imobiliaria is None and n.contabilidade is None

    def test_sem_parcela_e_sem_origem_fica_sem_vinculo(self, db):
        n = NotificacaoFactory(parcela=None)
        assert n.origem == '' and n.imobiliaria is None and n.contabilidade is None

    def test_organizacao_e_historico_nao_acompanha_o_contrato(self, cenario):
        parcela = _parcela(cenario['imob_a'])
        n = NotificacaoFactory(parcela=parcela)
        type(parcela.contrato).objects.filter(pk=parcela.contrato_id).update(
            imobiliaria=cenario['imob_x'])
        n = Notificacao.objects.get(pk=n.pk)
        n.status = StatusNotificacao.ENVIADA
        n.save()
        n.refresh_from_db()
        assert n.imobiliaria == cenario['imob_a']

    def test_bulk_de_vencimento_preenche_organizacao(self, cenario):
        from notificacoes.tasks import _preparar_notificacao_vencimento
        parcela = _parcela(cenario['imob_a'], comprador=CompradorFactory(email='c@ex.com'))
        notif = _preparar_notificacao_vencimento(parcela, TipoNotificacao.EMAIL)
        Notificacao.objects.bulk_create([notif])
        salva = Notificacao.objects.get()
        assert salva.origem == OrigemNotificacao.PARCELA
        assert salva.imobiliaria == cenario['imob_a']
        assert salva.contabilidade == cenario['contab_1']

    def test_regua_core_tasks_preenche_organizacao(self, cenario):
        from core.tasks import _registrar_notificacao
        n = _registrar_notificacao(_parcela(cenario['imob_a']), TipoNotificacao.EMAIL,
                                   'c@ex.com', 'Aviso', 'texto')
        assert (n.origem, n.imobiliaria) == (OrigemNotificacao.PARCELA, cenario['imob_a'])

    def test_envio_direto_financeiro_preenche_organizacao(self, cenario):
        from financeiro.views import _registrar_notificacao_direta
        _registrar_notificacao_direta(_parcela(cenario['imob_a']), TipoNotificacao.EMAIL,
                                      'c@ex.com', 'Boleto', 'texto', sucesso=True)
        n = Notificacao.objects.get()
        assert (n.origem, n.imobiliaria) == (OrigemNotificacao.PARCELA, cenario['imob_a'])

    def test_agendamento_boleto_criado_preenche_organizacao(self, cenario):
        from notificacoes.boleto_notificacao import BoletoNotificacaoService
        parcela = _parcela(cenario['imob_a'],
                           comprador=CompradorFactory(email='c@ex.com', notificar_email=True))
        res = BoletoNotificacaoService().agendar_notificacao_boleto_criado(parcela)
        assert res['agendadas']
        for n in Notificacao.objects.filter(pk__in=res['agendadas']):
            assert n.origem == OrigemNotificacao.PARCELA
            assert n.imobiliaria == cenario['imob_a']

    def test_comprovante_do_bot_tem_origem_comprador(self, cenario):
        from notificacoes.whatsapp_bot import WhatsAppBotService
        parcela = _parcela(cenario['imob_a'])
        sessao = MagicMock()
        sessao.numero_whatsapp = '5531999990001'
        sessao.comprador = parcela.contrato.comprador
        with patch.object(WhatsAppBotService, '_responder'):
            WhatsAppBotService()._registrar_comprovante(sessao, parcela.pk, MagicMock())
        n = Notificacao.objects.get()
        assert n.origem == OrigemNotificacao.COMPRADOR
        assert n.imobiliaria == cenario['imob_a']
        assert n.contabilidade == cenario['contab_1']


# ---------------------------------------------------------------------------
# Escopo de visualização (uma linha da tabela por teste)
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestEscopoPorOrigem:
    def test_parcela_imobiliaria_do_contrato(self, cenario):
        minha = NotificacaoFactory(parcela=_parcela(cenario['imob_a']))
        alheia = NotificacaoFactory(parcela=_parcela(cenario['imob_x']))
        visiveis = _visiveis(cenario['usuario'])
        assert minha in visiveis and alheia not in visiveis

    def test_contrato_imobiliaria_do_contrato(self, cenario):
        minha = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTRATO,
                                   imobiliaria=cenario['imob_a'])
        alheia = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTRATO,
                                    imobiliaria=cenario['imob_x'])
        visiveis = _visiveis(cenario['usuario'])
        assert minha in visiveis and alheia not in visiveis

    def test_comprador_organizacao_responsavel_pelo_envio(self, cenario):
        minha = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.COMPRADOR,
                                   imobiliaria=cenario['imob_a'])
        sem_org = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.COMPRADOR)
        visiveis = _visiveis(cenario['usuario'])
        assert minha in visiveis and sem_org not in visiveis

    def test_imobiliaria_usuarios_autorizados(self, cenario):
        minha = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.IMOBILIARIA,
                                   imobiliaria=cenario['imob_a'])
        # Mesma contabilidade, outra imobiliária: o acesso é por imobiliária.
        vizinha = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.IMOBILIARIA,
                                     imobiliaria=cenario['imob_b'])
        visiveis = _visiveis(cenario['usuario'])
        assert minha in visiveis and vizinha not in visiveis

    def test_contabilidade_usuarios_autorizados(self, cenario):
        minha = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTABILIDADE,
                                   contabilidade=cenario['contab_1'])
        alheia = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTABILIDADE,
                                    contabilidade=ContabilidadeFactory())
        visiveis = _visiveis(cenario['usuario'])
        assert minha in visiveis and alheia not in visiveis

    def test_sistema_so_administrador_global(self, cenario):
        n = NotificacaoFactory(parcela=None, origem=OrigemNotificacao.SISTEMA)
        assert n not in _visiveis(cenario['usuario'])
        assert n not in _visiveis(UserFactory(is_staff=True))  # D30: staff não é global
        assert n in _visiveis(SuperUserFactory())

    def test_sem_vinculo_so_administrador_global(self, cenario):
        n = NotificacaoFactory(parcela=None)
        assert n not in _visiveis(cenario['usuario'])
        assert n in _visiveis(SuperUserFactory())

    def test_usuario_sem_acesso_nao_ve_nada(self, cenario):
        NotificacaoFactory(parcela=_parcela(cenario['imob_a']))
        assert _visiveis(UserFactory()) == set()


# ---------------------------------------------------------------------------
# Telas: histórico, painel, reenvio e ficha do comprador
# ---------------------------------------------------------------------------

@pytest.fixture
def telas(cenario):
    return {
        **cenario,
        'minha': NotificacaoFactory(parcela=_parcela(cenario['imob_a'])),
        'contab': NotificacaoFactory(parcela=None, origem=OrigemNotificacao.CONTABILIDADE,
                                     contabilidade=cenario['contab_1']),
        'alheia': NotificacaoFactory(parcela=_parcela(cenario['imob_x'])),
        'sistema': NotificacaoFactory(parcela=None, origem=OrigemNotificacao.SISTEMA),
    }


@pytest.mark.django_db
class TestTelasRespeitamOrigem:
    def test_historico(self, client, telas):
        client.force_login(telas['usuario'])
        resp = client.get(reverse('notificacoes:listar'))
        assert set(resp.context['notificacoes']) == {telas['minha'], telas['contab']}

    def test_painel(self, client, telas):
        client.force_login(telas['usuario'])
        resp = client.get(reverse('notificacoes:painel_mensagens'))
        assert set(resp.context['notificacoes']) == {telas['minha'], telas['contab']}
        assert resp.context['total'] == 2

    @pytest.mark.parametrize('chave', ['alheia', 'sistema'])
    def test_reenvio_fora_do_escopo_da_404_e_nao_altera(self, client, telas, chave):
        notif = telas[chave]
        Notificacao.objects.filter(pk=notif.pk).update(status=StatusNotificacao.ERRO)
        client.force_login(telas['usuario'])
        with patch('notificacoes.tasks.reenviar_notificacao') as task:
            resp = client.post(reverse('notificacoes:reenviar', args=[notif.pk]))
        assert resp.status_code == 404
        task.assert_not_called()
        notif.refresh_from_db()
        assert notif.status == StatusNotificacao.ERRO

    @pytest.mark.parametrize('chave', ['minha', 'contab'])
    def test_reenvio_no_escopo(self, client, telas, chave):
        client.force_login(telas['usuario'])
        with patch('notificacoes.tasks.reenviar_notificacao') as task:
            resp = client.post(reverse('notificacoes:reenviar', args=[telas[chave].pk]))
        assert resp.status_code == 200
        task.assert_called_once_with(telas[chave].pk)

    def test_superusuario_reenvia_notificacao_de_sistema(self, client, telas):
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        with patch('notificacoes.tasks.reenviar_notificacao') as task:
            resp = client.post(reverse('notificacoes:reenviar', args=[telas['sistema'].pk]))
        assert resp.status_code == 200
        task.assert_called_once()

    def test_ficha_do_comprador_so_mostra_notificacoes_visiveis(self, client, cenario):
        comprador = CompradorFactory()
        minha = NotificacaoFactory(parcela=_parcela(cenario['imob_a'], comprador=comprador))
        NotificacaoFactory(parcela=_parcela(cenario['imob_x'], comprador=comprador))
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('core:editar_comprador', args=[comprador.pk]))
        assert list(resp.context['notificacoes_recentes']) == [minha]


# ---------------------------------------------------------------------------
# Data migration (backfill das notificações existentes)
# ---------------------------------------------------------------------------

@pytest.mark.django_db
class TestBackfillOrganizacao:
    def test_preenche_pela_parcela_e_deixa_sem_vinculo_vazias(self, cenario):
        com_parcela = NotificacaoFactory(parcela=_parcela(cenario['imob_a']))
        sem_parcela = NotificacaoFactory(parcela=None)
        # Estado anterior à migração: nada gravado.
        Notificacao.objects.update(imobiliaria=None, contabilidade=None, origem='')

        assert preencher_organizacao_historico(Notificacao) == 1

        com_parcela.refresh_from_db()
        sem_parcela.refresh_from_db()
        assert com_parcela.origem == OrigemNotificacao.PARCELA
        assert com_parcela.imobiliaria == cenario['imob_a']
        assert com_parcela.contabilidade == cenario['contab_1']
        assert (sem_parcela.origem, sem_parcela.imobiliaria, sem_parcela.contabilidade) == (
            '', None, None)
        # Depois do backfill o escopo é o mesmo de antes (imobiliária do contrato).
        assert _visiveis(cenario['usuario']) == {com_parcela}

    def test_nao_sobrescreve_organizacao_ja_gravada(self, cenario):
        n = NotificacaoFactory(parcela=_parcela(cenario['imob_a']))
        Notificacao.objects.filter(pk=n.pk).update(imobiliaria=cenario['imob_x'])
        assert preencher_organizacao_historico(Notificacao) == 0
        n.refresh_from_db()
        assert n.imobiliaria == cenario['imob_x']

    def test_migracao_chama_o_backfill(self):
        import importlib
        mig = importlib.import_module(
            'notificacoes.migrations.0018_notificacao_organizacao_origem')
        run_python = [op for op in mig.Migration.operations
                      if op.__class__.__name__ == 'RunPython']
        assert run_python and run_python[0].code is mig.preencher_organizacao
