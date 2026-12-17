"""
D35 (HU-19, bug 34) — Atendimento humano no WhatsApp.

Situações e transições validadas, pausa do robô pela chave imobiliária + canal
+ telefone, encerramento manual e por inatividade (prazo parametrizado),
permissão de atendimento, histórico e duplicidade.
"""
import datetime
import importlib
from unittest.mock import patch

from django.apps import apps as django_apps
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import AcessoUsuario, ParametroSistema, PerfilUsuario
from core.parametros import invalidar_cache
from notificacoes import atendimento_whatsapp as svc
from notificacoes.models import (
    AtendimentoWhatsApp, ConfiguracaoWhatsApp, EventoAtendimentoWhatsApp,
    SessaoConversaWhatsApp,
)
from notificacoes.whatsapp_bot import WhatsAppBotService
from tests.fixtures.factories import (
    AcessoUsuarioFactory, CompradorFactory, ContratoFactory, ImobiliariaFactory,
    ImovelFactory, UserFactory,
)

NUMERO = '5531999990001'


class Base(TestCase):
    def setUp(self):
        invalidar_cache()
        self.addCleanup(invalidar_cache)
        self.respostas = []
        patcher = patch.object(
            WhatsAppBotService, '_responder',
            side_effect=lambda tel, txt, cfg: self.respostas.append((tel, txt, cfg)),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bot = WhatsAppBotService()
        self.canal = ConfiguracaoWhatsApp.objects.create(
            nome='Canal A', provedor='EVOLUTION', instancia='inst-a')
        self.canal_b = ConfiguracaoWhatsApp.objects.create(
            nome='Canal B', provedor='EVOLUTION', instancia='inst-b')
        self.imob_a = ImobiliariaFactory()
        self.imob_b = ImobiliariaFactory()
        self.comprador = CompradorFactory(celular='31999990001', telefone='')
        self.contrato_a = ContratoFactory(
            comprador=self.comprador, numero_contrato='A-1',
            imovel=ImovelFactory(imobiliaria=self.imob_a))

    def atendente(self, imob, **kw):
        acesso = AcessoUsuarioFactory(
            contabilidade=imob.contabilidade, imobiliaria=imob,
            pode_atender_whatsapp=True, **kw)
        return acesso.usuario

    def enviar(self, texto, canal=None, numero=NUMERO, tipo='text'):
        antes = len(self.respostas)
        self.bot.processar(numero, texto, tipo, canal or self.canal)
        return self.respostas[antes:]

    def abrir(self, imob=None, canal=None, numero=NUMERO):
        at, _ = svc.solicitar(imobiliaria=imob or self.imob_a, config_wa=canal or self.canal,
                              telefone=numero, comprador=self.comprador, contrato=self.contrato_a)
        return at


class TestTransicoes(Base):
    def test_ciclo_completo_e_historico(self):
        u1 = self.atendente(self.imob_a)
        u2 = self.atendente(self.imob_a)
        at = self.abrir()
        self.assertEqual(at.situacao, 'AGUARDANDO')

        svc.assumir(at, u1)
        at.refresh_from_db()
        self.assertEqual((at.situacao, at.responsavel), ('EM_ATENDIMENTO', u1))
        self.assertIsNotNone(at.assumido_em)

        svc.transferir(at, u1, u2)
        at.refresh_from_db()
        self.assertEqual(at.responsavel, u2)

        svc.encerrar(at, u2)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'ENCERRADO')
        self.assertEqual(at.motivo_encerramento, 'MANUAL')
        self.assertEqual(at.situacao_contato, 'AUTOMATICO')

        eventos = list(at.eventos.values_list(
            'tipo', 'de_situacao', 'para_situacao', 'usuario_id', 'responsavel_anterior_id',
            'responsavel_id'))
        self.assertEqual(eventos, [
            ('SOLICITADO', 'AUTOMATICO', 'AGUARDANDO', None, None, None),
            ('ASSUMIDO', 'AGUARDANDO', 'EM_ATENDIMENTO', u1.pk, None, u1.pk),
            ('TRANSFERIDO', 'EM_ATENDIMENTO', 'EM_ATENDIMENTO', u1.pk, u1.pk, u2.pk),
            ('ENCERRADO_MANUAL', 'EM_ATENDIMENTO', 'ENCERRADO', u2.pk, None, u2.pk),
            ('RETOMADO_AUTOMATICO', 'ENCERRADO', 'AUTOMATICO', None, None, u2.pk),
        ])
        self.assertTrue(all(e.criado_em for e in at.eventos.all()))
        # o comprador é avisado do encerramento pelo mesmo canal
        self.assertEqual(self.respostas[-1][0], NUMERO)
        self.assertEqual(self.respostas[-1][2], self.canal)
        self.assertIn('encerrado', self.respostas[-1][1])

    def test_transicoes_invalidas_sao_recusadas(self):
        u1 = self.atendente(self.imob_a)
        u2 = self.atendente(self.imob_a)
        at = self.abrir()
        # aguardando: não transfere (precisa ser assumido); encerrar exige motivo (rev. 2)
        with self.assertRaises(svc.JustificativaInvalida):
            svc.encerrar(at, u1)
        with self.assertRaises(svc.TransicaoInvalida):
            svc.transferir(at, u1, u2)
        svc.assumir(at, u1)
        # em atendimento: não pode ser "assumido" de novo
        with self.assertRaises(svc.TransicaoInvalida):
            svc.assumir(at, u2)
        # transferir para o próprio responsável não é transição
        with self.assertRaises(svc.TransicaoInvalida):
            svc.transferir(at, u1, u1)
        svc.encerrar(at, u1)
        # encerrado/retomado: nada mais
        for acao in (lambda: svc.assumir(at, u1), lambda: svc.encerrar(at, u1, 'TESTE'),
                     lambda: svc.transferir(at, u1, u2)):
            with self.assertRaises(svc.TransicaoInvalida):
                acao()
        at.refresh_from_db()
        with self.assertRaises(svc.TransicaoInvalida):
            svc._transicionar(at, 'AUTOMATICO', EventoAtendimentoWhatsApp.RETOMADO_AUTOMATICO)
        self.assertEqual(at.eventos.count(), 4)   # nenhuma recusa gravou evento

    def test_tabela_de_transicoes_da_decisao(self):
        pares = {(de, para) for de, para, _ in svc.TRANSICOES if de != para}
        self.assertEqual(pares, {
            ('AUTOMATICO', 'AGUARDANDO'), ('AGUARDANDO', 'EM_ATENDIMENTO'),
            ('EM_ATENDIMENTO', 'ENCERRADO'), ('AGUARDANDO', 'ENCERRADO'),
            ('ENCERRADO', 'AUTOMATICO'),
        })
        # D35 rev. 2: aguardando → encerrado só manual (com motivo), nunca por inatividade
        self.assertEqual(
            {t for de, para, t in svc.TRANSICOES if (de, para) == ('AGUARDANDO', 'ENCERRADO')},
            {'ENCERRADO_MANUAL'})


class TestPausaDoRobo(Base):
    def test_pedido_pausa_e_encerramento_retoma(self):
        self.enviar('oi')
        self.enviar('0')
        at = AtendimentoWhatsApp.objects.get()
        self.assertEqual((at.imobiliaria, at.configuracao, at.numero_whatsapp),
                         (self.imob_a, self.canal, NUMERO))

        self.assertEqual(self.enviar('1'), [])
        self.assertEqual(self.enviar('', tipo='media'), [])
        self.assertEqual(list(at.mensagens.values_list('tipo', 'texto')),
                         [('text', '1'), ('media', '')])

        u = self.atendente(self.imob_a)
        svc.assumir(at, u)
        self.assertEqual(self.enviar('alô?'), [])
        svc.encerrar(at, u)
        self.assertNotIn('atendimento_solicitado_em',
                         SessaoConversaWhatsApp.objects.get(numero_whatsapp=NUMERO).dados)

        respostas = self.enviar('menu')
        self.assertTrue(respostas)
        self.assertIn('Como posso ajudar', respostas[-1][1])
        # novo pedido depois do encerramento abre outro atendimento
        self.enviar('0')
        self.assertEqual(AtendimentoWhatsApp.objects.abertos().count(), 1)
        self.assertEqual(AtendimentoWhatsApp.objects.count(), 2)

    def test_outro_canal_nao_fica_pausado(self):
        self.enviar('oi')
        self.enviar('0')
        respostas = self.enviar('menu', canal=self.canal_b)
        self.assertTrue(respostas)

    def test_atendimento_de_outra_imobiliaria_nao_bloqueia(self):
        """Mesmo telefone e canal: a conversa sobre o contrato da imobiliária B segue."""
        contrato_b = ContratoFactory(
            comprador=self.comprador, numero_contrato='B-1',
            imovel=ImovelFactory(imobiliaria=self.imob_b))
        self.abrir(imob=self.imob_a)
        sessao = SessaoConversaWhatsApp.objects.create(
            numero_whatsapp=NUMERO, instancia='inst-a', comprador=self.comprador,
            estado=SessaoConversaWhatsApp.MENU, dados={'contrato_id': contrato_b.pk})
        respostas = self.enviar('menu')
        self.assertTrue(respostas)
        self.assertIn('B-1', respostas[-1][1])

        # a mesma conversa voltada ao contrato da imobiliária A fica pausada
        sessao.dados = {'contrato_id': self.contrato_a.pk}
        sessao.save()
        self.assertEqual(self.enviar('menu'), [])

    def test_chave_considera_o_telefone(self):
        self.abrir()
        outro = CompradorFactory(celular='31988887777', telefone='')
        ContratoFactory(comprador=outro, imovel=ImovelFactory(imobiliaria=self.imob_a))
        self.assertTrue(self.enviar('oi', numero='5531988887777'))

    def test_limpeza_de_sessoes_preserva_conversa_em_atendimento(self):
        self.enviar('oi')
        self.enviar('0')
        SessaoConversaWhatsApp.objects.update(
            atualizado_em=timezone.now() - datetime.timedelta(hours=2))
        call_command('limpar_sessoes_whatsapp', '--minutos', '30', stdout=open('/dev/null', 'w'))
        self.assertTrue(SessaoConversaWhatsApp.objects.filter(numero_whatsapp=NUMERO).exists())


class TestDuplicidade(Base):
    def test_solicitar_duas_vezes_devolve_o_mesmo(self):
        at1, novo1 = svc.solicitar(imobiliaria=self.imob_a, config_wa=self.canal, telefone=NUMERO)
        at2, novo2 = svc.solicitar(imobiliaria=self.imob_a, config_wa=self.canal, telefone=NUMERO)
        self.assertTrue(novo1)
        self.assertFalse(novo2)
        self.assertEqual(at1.pk, at2.pk)
        self.assertEqual(at1.eventos.count(), 1)

    def test_banco_recusa_dois_abertos_para_a_mesma_chave(self):
        self.abrir()
        with self.assertRaises(IntegrityError), transaction.atomic():
            AtendimentoWhatsApp.objects.create(
                imobiliaria=self.imob_a, configuracao=self.canal, numero_whatsapp=NUMERO)

    def test_chaves_diferentes_abrem_atendimentos_separados(self):
        self.abrir(imob=self.imob_a)
        self.abrir(imob=self.imob_b)
        self.abrir(canal=self.canal_b)
        self.assertEqual(AtendimentoWhatsApp.objects.abertos().count(), 3)


class TestInatividade(Base):
    def _envelhecer(self, at, horas):
        AtendimentoWhatsApp.objects.filter(pk=at.pk).update(
            ultima_atividade_em=timezone.now() - datetime.timedelta(hours=horas))

    def _aguardando_comprador(self, canal=None):
        at = self.abrir(canal=canal)
        u = self.atendente(self.imob_a)
        svc.assumir(at, u)
        svc.registrar_resposta(at, u)
        return at

    def test_padrao_24_horas(self):
        self.assertEqual(svc.prazo_inatividade(), datetime.timedelta(hours=24))
        recente = self._aguardando_comprador()
        antigo = self._aguardando_comprador(canal=self.canal_b)
        self._envelhecer(recente, 23)
        self._envelhecer(antigo, 25)
        self.assertEqual(svc.encerrar_inativos(), 1)
        recente.refresh_from_db()
        antigo.refresh_from_db()
        self.assertEqual(recente.situacao, 'EM_ATENDIMENTO')
        self.assertEqual((antigo.situacao, antigo.motivo_encerramento), ('ENCERRADO', 'INATIVIDADE'))
        self.assertEqual(
            list(antigo.eventos.values_list('tipo', 'de_situacao', 'usuario'))[-2:],
            [('ENCERRADO_INATIVIDADE', 'EM_ATENDIMENTO', None),
             ('RETOMADO_AUTOMATICO', 'ENCERRADO', None)])

    def test_prazo_parametrizado(self):
        ParametroSistema.objects.update_or_create(
            chave=svc.PARAM_INATIVIDADE, defaults={'valor': '2', 'tipo': 'int', 'grupo': 'notificacao'})
        invalidar_cache()
        at = self._aguardando_comprador()
        self._envelhecer(at, 3)
        self.assertEqual(svc.encerrar_inativos(), 1)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'ENCERRADO')
        self.assertEqual(at.eventos.filter(tipo='ENCERRADO_INATIVIDADE',
                                           de_situacao='EM_ATENDIMENTO').count(), 1)

    def test_prazo_invalido_volta_ao_padrao(self):
        ParametroSistema.objects.update_or_create(
            chave=svc.PARAM_INATIVIDADE, defaults={'valor': '0', 'tipo': 'int', 'grupo': 'notificacao'})
        invalidar_cache()
        self.assertEqual(svc.prazo_inatividade(), datetime.timedelta(hours=24))

    def test_mensagem_do_comprador_renova_a_atividade(self):
        self.enviar('oi')
        self.enviar('0')
        at = AtendimentoWhatsApp.objects.get()
        self._envelhecer(at, 30)
        self.enviar('ainda estou aqui')
        self.assertEqual(svc.encerrar_inativos(), 0)

    @override_settings(TASK_TOKEN='tok-teste')
    def test_tarefa_http(self):
        at = self._aguardando_comprador()
        self._envelhecer(at, 48)
        resp = self.client.post(reverse('core:task_encerrar_atendimentos_whatsapp'),
                                HTTP_X_TASK_TOKEN='tok-teste')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['items_processed'], 1)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'ENCERRADO')

    @override_settings(TASK_TOKEN='tok-teste')
    def test_tarefa_http_exige_token(self):
        resp = self.client.post(reverse('core:task_encerrar_atendimentos_whatsapp'))
        self.assertIn(resp.status_code, (401, 403, 503))


class TestPermissoes(Base):
    def test_sem_permissao_nao_assume_transfere_nem_encerra(self):
        at = self.abrir()
        sem_flag = AcessoUsuarioFactory(
            contabilidade=self.imob_a.contabilidade, imobiliaria=self.imob_a).usuario
        outra_imob = self.atendente(self.imob_b)
        inativo = AcessoUsuarioFactory(
            contabilidade=self.imob_a.contabilidade, imobiliaria=self.imob_a,
            pode_atender_whatsapp=True, ativo=False).usuario
        for u in (sem_flag, outra_imob, inativo, UserFactory()):
            with self.assertRaises(svc.SemPermissaoAtendimento):
                svc.assumir(at, u)
        dono = self.atendente(self.imob_a)
        svc.assumir(at, dono)
        for u in (sem_flag, outra_imob):
            with self.assertRaises(svc.SemPermissaoAtendimento):
                svc.encerrar(at, u)
            with self.assertRaises(svc.SemPermissaoAtendimento):
                svc.transferir(at, u, dono)
        at.refresh_from_db()
        self.assertEqual((at.situacao, at.responsavel), ('EM_ATENDIMENTO', dono))

    def test_transferencia_so_para_quem_atende_na_mesma_imobiliaria(self):
        at = self.abrir()
        dono = self.atendente(self.imob_a)
        svc.assumir(at, dono)
        sem_flag = AcessoUsuarioFactory(
            contabilidade=self.imob_a.contabilidade, imobiliaria=self.imob_a).usuario
        for destino in (sem_flag, self.atendente(self.imob_b), UserFactory(is_superuser=True)):
            with self.assertRaises(svc.SemPermissaoAtendimento):
                svc.transferir(at, dono, destino)

    def test_admin_global_pode_tudo(self):
        admin = UserFactory(is_superuser=True, is_staff=True)
        colega = self.atendente(self.imob_a)
        at = self.abrir()
        svc.assumir(at, admin)
        svc.transferir(at, admin, colega)
        svc.encerrar(at, admin)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'ENCERRADO')


class TestTela(Base):
    def setUp(self):
        super().setUp()
        self.u_a = self.atendente(self.imob_a)
        self.at_a = self.abrir(imob=self.imob_a)
        self.at_b = self.abrir(imob=self.imob_b)

    def test_lista_mostra_so_a_imobiliaria_do_usuario(self):
        self.client.force_login(self.u_a)
        resp = self.client.get(reverse('notificacoes:atendimentos'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([a.pk for a in resp.context['aguardando']], [self.at_a.pk])
        self.assertContains(resp, 'Aguardando atendente')

    def test_sem_permissao_recebe_403(self):
        sem_flag = AcessoUsuarioFactory(
            contabilidade=self.imob_a.contabilidade, imobiliaria=self.imob_a).usuario
        self.client.force_login(sem_flag)
        self.assertEqual(self.client.get(reverse('notificacoes:atendimentos')).status_code, 403)
        resp = self.client.post(reverse('notificacoes:atendimento_assumir', args=[self.at_a.pk]))
        self.assertEqual(resp.status_code, 403)
        self.at_a.refresh_from_db()
        self.assertEqual(self.at_a.situacao, 'AGUARDANDO')

    def test_atendimento_de_outra_imobiliaria_da_404(self):
        self.client.force_login(self.u_a)
        for nome in ('atendimento_assumir', 'atendimento_encerrar', 'atendimento_transferir'):
            resp = self.client.post(reverse(f'notificacoes:{nome}', args=[self.at_b.pk]))
            self.assertEqual(resp.status_code, 404)
        self.assertEqual(
            self.client.get(reverse('notificacoes:atendimento_detalhe', args=[self.at_b.pk])).status_code,
            404)
        self.at_b.refresh_from_db()
        self.assertEqual(self.at_b.situacao, 'AGUARDANDO')

    def test_assumir_transferir_encerrar_pela_tela(self):
        colega = self.atendente(self.imob_a)
        self.client.force_login(self.u_a)
        self.client.post(reverse('notificacoes:atendimento_assumir', args=[self.at_a.pk]))
        self.at_a.refresh_from_db()
        self.assertEqual(self.at_a.responsavel, self.u_a)

        # transferir para alguém de outra imobiliária é recusado
        estranho = self.atendente(self.imob_b)
        self.client.post(reverse('notificacoes:atendimento_transferir', args=[self.at_a.pk]),
                         {'destino': estranho.pk})
        self.at_a.refresh_from_db()
        self.assertEqual(self.at_a.responsavel, self.u_a)

        self.client.post(reverse('notificacoes:atendimento_transferir', args=[self.at_a.pk]),
                         {'destino': colega.pk})
        self.at_a.refresh_from_db()
        self.assertEqual(self.at_a.responsavel, colega)

        self.client.post(reverse('notificacoes:atendimento_encerrar', args=[self.at_a.pk]))
        self.at_a.refresh_from_db()
        self.assertEqual(self.at_a.situacao, 'ENCERRADO')

        resp = self.client.get(reverse('notificacoes:atendimento_detalhe', args=[self.at_a.pk]))
        self.assertContains(resp, 'Atendimento transferido')
        self.assertContains(resp, 'Encerrado pelo atendente')

    def test_get_nas_acoes_nao_altera(self):
        self.client.force_login(self.u_a)
        resp = self.client.get(reverse('notificacoes:atendimento_assumir', args=[self.at_a.pk]))
        self.assertEqual(resp.status_code, 405)


class TestMigracaoDaPermissao(TestCase):
    def test_concede_so_a_acessos_ativos_de_administradores(self):
        mig = importlib.import_module('core.migrations.0036_acesso_pode_atender_whatsapp')
        admin_ativo = AcessoUsuarioFactory()
        PerfilUsuario.objects.update_or_create(usuario=admin_ativo.usuario, defaults={'papel': 'ADMIN'})
        admin_revogado = AcessoUsuarioFactory(ativo=False)
        PerfilUsuario.objects.update_or_create(usuario=admin_revogado.usuario, defaults={'papel': 'ADMIN'})
        comum = AcessoUsuarioFactory()
        PerfilUsuario.objects.update_or_create(usuario=comum.usuario, defaults={'papel': 'COMUM'})
        sem_perfil = AcessoUsuarioFactory()

        mig.conceder_aos_administradores(django_apps, None)

        valores = dict(AcessoUsuario.objects.values_list('pk', 'pode_atender_whatsapp'))
        self.assertTrue(valores[admin_ativo.pk])
        self.assertFalse(valores[admin_revogado.pk])
        self.assertFalse(valores[comum.pk])
        self.assertFalse(valores[sem_perfil.pk])


class TestConcessaoAuditada(TestCase):
    def test_permissao_de_atendimento_entra_na_auditoria_do_acesso(self):
        from core.models import LogAuditoria
        imob = ImobiliariaFactory()
        alvo = UserFactory()
        staff = UserFactory(is_staff=True, is_superuser=True)
        self.client.force_login(staff)
        r = self.client.post(reverse('core:criar_acesso'), {
            'usuario': alvo.pk, 'contabilidade': imob.contabilidade.pk,
            'imobiliaria': imob.pk, 'pode_editar': 'on', 'pode_atender_whatsapp': 'on'})
        self.assertEqual(r.status_code, 302)
        ac = AcessoUsuario.objects.get(usuario=alvo, imobiliaria=imob)
        self.assertTrue(ac.pode_atender_whatsapp)
        log = LogAuditoria.objects.get(acao='ACESSO_CONCEDIDO')
        self.assertIs(log.dados['depois']['pode_atender_whatsapp'], True)
