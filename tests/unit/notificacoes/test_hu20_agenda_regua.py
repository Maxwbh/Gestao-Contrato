"""
HU-20 — Régua de cobrança como agenda: quando sai a próxima mensagem, para
quem e por qual canal; prévia, teste para o próprio operador e estimativa de
destinatários com a mesma seleção do processamento real (sem enviar).

Inclui o cenário funcional da revisão: canal desabilitado, uma entrega e uma
falha; repetir o processamento no mesmo dia repete só a falha.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.core import mail
from django.urls import reverse

from notificacoes import regua
from notificacoes.models import (
    Notificacao, StatusNotificacao, TipoGatilho, TipoNotificacao,
)
from tests.fixtures.factories import (
    AcessoUsuarioFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
    ParcelaFactory, RegraNotificacaoFactory, UserFactory,
)

HOJE = date.today()


def _parcela(imob, vencimento, email='comprador@exemplo.com', notificar_email=True):
    contrato = ContratoFactory(imovel=ImovelFactory(imobiliaria=imob))
    comprador = contrato.comprador
    comprador.email = email
    comprador.notificar_email = notificar_email
    comprador.save()
    return ParcelaFactory(contrato=contrato, data_vencimento=vencimento)


@pytest.fixture
def cenario(db):
    """Usuário da imobiliária A; parcelas que vencem em 5 dias (padrão antes)."""
    acesso = AcessoUsuarioFactory()
    imob = acesso.imobiliaria
    venc = HOJE + timedelta(days=5)
    return {
        'usuario': acesso.usuario,
        'imob': imob,
        'recebe': _parcela(imob, venc, email='recebe@exemplo.com'),
        'sem_canal': _parcela(imob, venc, notificar_email=False),
        'outra_imob': _parcela(ImobiliariaFactory(), venc, email='alheia@exemplo.com'),
    }


def _item(chave):
    item = regua.item_por_chave(chave)
    assert item is not None
    return item


@pytest.mark.django_db
class TestAgendaSemNomesInternos:
    def test_sem_regras_mostra_padroes_como_agenda(self, client, settings, cenario):
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        settings.NOTIFICACAO_DIAS_INADIMPLENCIA = 3
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('notificacoes:listar_regras'))
        assert resp.status_code == 200
        chaves = [linha['item'].chave for linha in resp.context['agenda']]
        assert chaves == ['padrao-antes', 'padrao-apos']
        html = resp.content.decode()
        assert '5 dias antes do vencimento' in html
        assert '3 dias depois do vencimento' in html
        for interno in ('NOTIFICACAO_DIAS', 'settings.py', '/api/tasks/', 'D-5', 'D+3'):
            assert interno not in html

    def test_regra_ativa_substitui_o_padrao_do_mesmo_lado(self, db):
        RegraNotificacaoFactory(tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO, dias_offset=2,
                                tipo_notificacao=TipoNotificacao.WHATSAPP)
        RegraNotificacaoFactory(tipo_gatilho=TipoGatilho.APOS_VENCIMENTO, dias_offset=10,
                                ativo=False)
        itens = regua.itens_regua()
        assert [(i.padrao, i.gatilho, i.dias, i.ativo) for i in itens] == [
            (False, 'ANTES', 2, True),
            (True, 'APOS', 3, True),       # regra inativa não substitui o padrão
            (False, 'APOS', 10, False),
        ]
        assert itens[0].quando == '2 dias antes do vencimento'
        assert itens[0].canal_nome == 'WhatsApp'


@pytest.mark.django_db
class TestEstimativaIgualAoProcessamento:
    def test_estimativa_bate_com_o_envio_real_e_nao_envia(self, settings, cenario):
        settings.NOTIFICACAO_DIAS_ANTECEDENCIA = 5
        user = cenario['usuario']
        item = _item('padrao-antes')

        est = regua.estimar(item, user)
        assert est['data_vencimento'] == HOJE + timedelta(days=5)
        assert est['destinatarios'] == 1      # só a parcela da imobiliária do usuário
        assert est['sem_canal'] == 1          # e-mail desligado no cadastro
        assert est['ja_notificadas'] == 0
        assert [c for _, c in est['exemplos']] == [cenario['recebe'].contrato.numero_contrato]
        assert Notificacao.objects.count() == 0 and mail.outbox == []

        from core.tasks import enviar_notificacoes_sync
        enviar_notificacoes_sync()
        enviadas_da_imob = Notificacao.objects.filter(
            parcela__contrato__imobiliaria=cenario['imob'], status=StatusNotificacao.ENVIADA)
        assert enviadas_da_imob.count() == est['destinatarios']

        depois = regua.estimar(item, user)
        assert depois['destinatarios'] == 0 and depois['ja_notificadas'] == 1
        hist = regua.historico_hoje(item, user)
        assert hist['enviadas'] == 1           # D18: a da outra imobiliária não aparece

    def test_tela_nao_grava_nem_envia(self, client, cenario):
        client.force_login(cenario['usuario'])
        client.get(reverse('notificacoes:listar_regras'))
        client.get(reverse('notificacoes:previa_regra'), {'item': 'padrao-antes'})
        assert Notificacao.objects.count() == 0 and mail.outbox == []

    def test_proximo_envio_por_canal(self, cenario):
        regra = RegraNotificacaoFactory(tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO,
                                        dias_offset=3, tipo_notificacao=TipoNotificacao.EMAIL)
        # vence em 5 dias: a regra de 3 dias antes sai daqui a 2 dias
        prox = regua.proximo_envio(_item(f'regra-{regra.pk}'), cenario['usuario'])
        assert prox['data_envio'] == HOJE + timedelta(days=2)
        assert prox['destinatarios'] == 1

    def test_proximo_envio_ignora_quem_nao_tem_o_canal(self, cenario):
        regra = RegraNotificacaoFactory(tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO,
                                        dias_offset=3, tipo_notificacao=TipoNotificacao.SMS)
        # ninguém aceita SMS (notificar_sms é falso por padrão)
        assert regua.proximo_envio(_item(f'regra-{regra.pk}'), cenario['usuario']) is None

    def test_regra_inativa_nao_tem_proximo_envio(self, cenario):
        regra = RegraNotificacaoFactory(dias_offset=3, ativo=False)
        assert regua.proximo_envio(_item(f'regra-{regra.pk}'), cenario['usuario']) is None


@pytest.mark.django_db
class TestPreviaETeste:
    def test_previa_usa_a_montagem_do_envio(self, client, cenario):
        from core.tasks import _mensagem_regra
        regra = RegraNotificacaoFactory(dias_offset=3)
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('notificacoes:previa_regra'), {'item': f'regra-{regra.pk}'})
        dados = resp.json()
        assert dados['sucesso'] and dados['canal'] == 'E-mail'
        parcela = regua._parcela_exemplo(HOJE + timedelta(days=3), cenario['imob'].nome)
        assert (dados['assunto'], dados['mensagem']) == _mensagem_regra(
            regra, parcela, HOJE + timedelta(days=3))
        assert 'Maria Exemplo' in dados['mensagem']

    def test_previa_item_inexistente(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.get(reverse('notificacoes:previa_regra'), {'item': 'regra-999999'})
        assert resp.status_code == 404

    def test_teste_exige_permissao_de_editar_a_regua(self, client, cenario):
        client.force_login(cenario['usuario'])
        resp = client.post(reverse('notificacoes:testar_regra'), {'item': 'padrao-antes'})
        assert resp.status_code == 403
        assert mail.outbox == []

    def test_teste_por_email_vai_para_o_operador(self, client, db):
        staff = UserFactory(is_staff=True, is_superuser=True, email='operador@exemplo.com')
        client.force_login(staff)
        resp = client.post(reverse('notificacoes:testar_regra'), {'item': 'padrao-antes'})
        assert resp.json()['sucesso'] is True
        assert [m.to for m in mail.outbox] == [['operador@exemplo.com']]
        assert mail.outbox[0].subject.startswith('[TESTE] ')
        assert Notificacao.objects.count() == 0

    def test_teste_respeita_o_modo_de_teste(self, client, settings, db):
        settings.TEST_MODE = True
        settings.TEST_RECIPIENT_EMAIL = 'teste@ambiente.com'
        client.force_login(UserFactory(is_staff=True, is_superuser=True, email='operador@exemplo.com'))
        resp = client.post(reverse('notificacoes:testar_regra'), {'item': 'padrao-antes'})
        dados = resp.json()
        assert dados['sucesso'] is True and 'modo de teste' in dados['mensagem']
        assert [m.to for m in mail.outbox] == [['teste@ambiente.com']]

    def test_teste_whatsapp_bloqueado_sem_telefone_de_teste(self, client, settings, db):
        settings.TEST_MODE = True
        regra = RegraNotificacaoFactory(tipo_notificacao=TipoNotificacao.WHATSAPP)
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        with patch('notificacoes.services.ServicoWhatsApp._enviar_twilio') as envio:
            resp = client.post(reverse('notificacoes:testar_regra'), {'item': f'regra-{regra.pk}'})
        assert resp.status_code == 400
        assert 'bloqueado' in resp.json()['erro']
        assert 'TEST_RECIPIENT' not in resp.json()['erro']
        envio.assert_not_called()

    def test_teste_sms_fora_do_modo_de_teste_nao_envia(self, client, db):
        regra = RegraNotificacaoFactory(tipo_notificacao=TipoNotificacao.SMS)
        client.force_login(UserFactory(is_staff=True, is_superuser=True))
        with patch('core.tasks._enviar_pelo_canal') as envio:
            resp = client.post(reverse('notificacoes:testar_regra'), {'item': f'regra-{regra.pk}'})
        assert resp.status_code == 400
        envio.assert_not_called()


@pytest.mark.django_db
class TestCenarioRepeticaoNoMesmoDia:
    """Canal desabilitado, uma entrega e uma falha; processar de novo no mesmo dia."""

    def test_reprocessar_repete_so_a_falha(self, cenario):
        from core.tasks import TaskResult, _processar_regra
        regra = RegraNotificacaoFactory(tipo_gatilho=TipoGatilho.ANTES_VENCIMENTO, dias_offset=5)
        falha = _parcela(cenario['imob'], HOJE + timedelta(days=5), email='falha@exemplo.com')
        chamadas = []

        def envio(canal, destinatario, assunto, mensagem):
            chamadas.append(destinatario)
            if destinatario == 'falha@exemplo.com':
                raise RuntimeError('caixa postal indisponível')

        with patch('core.tasks._enviar_pelo_canal', side_effect=envio):
            _processar_regra(regra, TaskResult('1a'))
            primeira = sorted(chamadas)
            chamadas.clear()
            _processar_regra(regra, TaskResult('2a'))

        # canal desligado: nunca tentado; a outra imobiliária entra (régua global)
        assert primeira == ['alheia@exemplo.com', 'falha@exemplo.com', 'recebe@exemplo.com']
        assert chamadas == ['falha@exemplo.com']
        status = list(Notificacao.objects.filter(parcela=falha).values_list('status', flat=True))
        assert sorted(status) == [StatusNotificacao.ERRO, StatusNotificacao.ERRO]
        assert Notificacao.objects.filter(parcela=cenario['recebe']).count() == 1
        assert not Notificacao.objects.filter(parcela=cenario['sem_canal']).exists()
