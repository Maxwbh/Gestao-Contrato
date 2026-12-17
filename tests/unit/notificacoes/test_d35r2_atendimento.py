"""
D35 (revisão 2) — Atendimento humano no WhatsApp.

- Encerrar solicitação "aguardando atendente" é permitido, com motivo obrigatório
  da lista ("Outros" exige texto); em atendimento o motivo é opcional. O motivo
  fica no histórico.
- Inatividade: só "em atendimento, aguardando o comprador" é encerrado
  automaticamente; quem falou por último é controlado (mensagem do comprador x
  resposta registrada pela equipe na tela).
- Menu "Comunicação" com "Atendimentos WhatsApp" só para quem atende (ou
  superusuário), com o contador do que aguarda resposta, no escopo do usuário.
- Administração global do atendimento: superusuário (staff não basta).
"""
import datetime

from django.urls import reverse
from django.utils import timezone

from core.navegacao import TELAS, buscar_telas, pode_ver
from notificacoes import atendimento_whatsapp as svc
from notificacoes.models import AtendimentoWhatsApp, EventoAtendimentoWhatsApp
from tests.fixtures.factories import AcessoUsuarioFactory, UserFactory
from tests.unit.notificacoes.test_d35_atendimento_whatsapp import Base


def _envelhecer(at, horas):
    AtendimentoWhatsApp.objects.filter(pk=at.pk).update(
        ultima_atividade_em=timezone.now() - datetime.timedelta(hours=horas))


class TestEncerrarAguardandoComMotivo(Base):
    def setUp(self):
        super().setUp()
        self.u = self.atendente(self.imob_a)

    def test_sem_motivo_recusa_e_nao_altera(self):
        at = self.abrir()
        with self.assertRaises(svc.JustificativaInvalida):
            svc.encerrar(at, self.u)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'AGUARDANDO')
        self.assertEqual(at.eventos.count(), 1)

    def test_motivo_fora_da_lista_recusa(self):
        at = self.abrir()
        with self.assertRaises(svc.JustificativaInvalida):
            svc.encerrar(at, self.u, 'QUALQUER')
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'AGUARDANDO')

    def test_cada_motivo_da_lista_encerra_e_fica_no_historico(self):
        for motivo in ('SOLICITACAO_INDEVIDA', 'RESOLVIDO_OUTRO_CANAL', 'DUPLICADO',
                       'DESISTENCIA', 'TESTE'):
            at = self.abrir()
            svc.encerrar(at, self.u, motivo)
            at.refresh_from_db()
            self.assertEqual((at.situacao, at.motivo_encerramento, at.justificativa_encerramento),
                             ('ENCERRADO', 'MANUAL', motivo))
            ev = at.eventos.get(tipo='ENCERRADO_MANUAL')
            self.assertEqual((ev.de_situacao, ev.justificativa, ev.usuario),
                             ('AGUARDANDO', motivo, self.u))
            self.assertEqual(at.situacao_contato, 'AUTOMATICO')

    def test_outros_exige_texto(self):
        at = self.abrir()
        with self.assertRaises(svc.JustificativaInvalida):
            svc.encerrar(at, self.u, 'OUTROS', '   ')
        svc.encerrar(at, self.u, 'OUTROS', 'Comprador ligou para a imobiliária')
        ev = at.eventos.get(tipo='ENCERRADO_MANUAL')
        self.assertEqual((ev.justificativa, ev.observacao),
                         ('OUTROS', 'Comprador ligou para a imobiliária'))

    def test_robo_volta_a_responder_depois_do_encerramento(self):
        self.enviar('oi')
        self.enviar('0')
        at = AtendimentoWhatsApp.objects.get()
        svc.encerrar(at, self.u, 'TESTE')
        self.assertTrue(self.enviar('menu'))   # o robô responde de novo
        self.assertEqual(at.mensagens.count(), 0)

    def test_sem_permissao_nao_encerra(self):
        at = self.abrir()
        outro = self.atendente(self.imob_b)
        with self.assertRaises(svc.SemPermissaoAtendimento):
            svc.encerrar(at, outro, 'TESTE')


class TestEncerrarEmAtendimentoMotivoOpcional(Base):
    def test_sem_motivo_encerra(self):
        u = self.atendente(self.imob_a)
        at = self.abrir()
        svc.assumir(at, u)
        svc.encerrar(at, u)
        at.refresh_from_db()
        self.assertEqual((at.situacao, at.justificativa_encerramento), ('ENCERRADO', ''))

    def test_com_motivo_registra(self):
        u = self.atendente(self.imob_a)
        at = self.abrir()
        svc.assumir(at, u)
        svc.encerrar(at, u, 'RESOLVIDO_OUTRO_CANAL')
        ev = at.eventos.get(tipo='ENCERRADO_MANUAL')
        self.assertEqual((ev.de_situacao, ev.justificativa),
                         ('EM_ATENDIMENTO', 'RESOLVIDO_OUTRO_CANAL'))

    def test_outros_sem_texto_recusa_tambem_em_atendimento(self):
        u = self.atendente(self.imob_a)
        at = self.abrir()
        svc.assumir(at, u)
        with self.assertRaises(svc.JustificativaInvalida):
            svc.encerrar(at, u, 'OUTROS')


class TestEncerrarPelaTela(Base):
    def setUp(self):
        super().setUp()
        self.u = self.atendente(self.imob_a)
        self.at = self.abrir()
        self.client.force_login(self.u)
        self.url = reverse('notificacoes:atendimento_encerrar', args=[self.at.pk])

    def test_sem_motivo_mostra_erro_e_nao_encerra(self):
        resp = self.client.post(self.url, follow=True)
        self.assertContains(resp, 'informe o motivo')
        self.at.refresh_from_db()
        self.assertEqual(self.at.situacao, 'AGUARDANDO')

    def test_com_motivo_encerra_e_historico_mostra(self):
        self.client.post(self.url, {'justificativa': 'OUTROS',
                                    'justificativa_texto': 'Número errado'})
        self.at.refresh_from_db()
        self.assertEqual(self.at.situacao, 'ENCERRADO')
        resp = self.client.get(reverse('notificacoes:atendimento_detalhe', args=[self.at.pk]))
        self.assertContains(resp, 'Motivo: Outros — Número errado')

    def test_lista_oferece_encerrar_com_motivo_para_quem_aguarda(self):
        resp = self.client.get(reverse('notificacoes:atendimentos'))
        self.assertContains(resp, self.url)
        self.assertContains(resp, 'Desistência do comprador')
        self.assertContains(resp, 'Motivo do encerramento…')


class TestInatividadeQuemFalouPorUltimo(Base):
    """Cada linha da tabela de inatividade da D35 (rev. 2)."""

    def setUp(self):
        super().setUp()
        self.u = self.atendente(self.imob_a)

    def test_aguardando_atendente_nao_encerra(self):
        at = self.abrir()
        _envelhecer(at, 24 * 10)
        self.assertEqual(svc.encerrar_inativos(), 0)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'AGUARDANDO')

    def test_em_atendimento_aguardando_o_comprador_encerra(self):
        at = self.abrir()
        svc.assumir(at, self.u)
        svc.registrar_resposta(at, self.u)
        at.refresh_from_db()
        self.assertEqual(at.descricao_situacao, 'Em atendimento, aguardando o comprador')
        _envelhecer(at, 25)
        self.assertEqual(svc.encerrar_inativos(), 1)
        at.refresh_from_db()
        self.assertEqual((at.situacao, at.motivo_encerramento), ('ENCERRADO', 'INATIVIDADE'))

    def test_em_atendimento_aguardando_o_comprador_dentro_do_prazo_nao_encerra(self):
        at = self.abrir()
        svc.assumir(at, self.u)
        svc.registrar_resposta(at, self.u)
        _envelhecer(at, 23)
        self.assertEqual(svc.encerrar_inativos(), 0)

    def test_em_atendimento_aguardando_a_equipe_nao_encerra(self):
        # Só assumido: assumir não é resposta ao comprador.
        at = self.abrir()
        svc.assumir(at, self.u)
        at.refresh_from_db()
        self.assertEqual(at.descricao_situacao, 'Em atendimento, aguardando a equipe')
        _envelhecer(at, 24 * 10)
        self.assertEqual(svc.encerrar_inativos(), 0)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'EM_ATENDIMENTO')

    def test_mensagem_do_comprador_depois_da_resposta_volta_a_aguardar_a_equipe(self):
        self.enviar('oi')
        self.enviar('0')
        at = AtendimentoWhatsApp.objects.get()
        svc.assumir(at, self.u)
        svc.registrar_resposta(at, self.u)
        self.enviar('Mas e a parcela de março?')
        at.refresh_from_db()
        self.assertEqual(at.ultima_interacao, 'COMPRADOR')
        _envelhecer(at, 24 * 10)
        self.assertEqual(svc.encerrar_inativos(), 0)

    def test_transferir_nao_conta_como_resposta(self):
        colega = self.atendente(self.imob_a)
        at = self.abrir()
        svc.assumir(at, self.u)
        svc.transferir(at, self.u, colega)
        at.refresh_from_db()
        self.assertEqual(at.ultima_interacao, 'COMPRADOR')

    def test_encerrado_nao_se_aplica(self):
        at = self.abrir()
        svc.encerrar(at, self.u, 'TESTE')
        _envelhecer(at, 48)
        self.assertEqual(svc.encerrar_inativos(), 0)
        self.assertEqual(at.eventos.filter(tipo='ENCERRADO_INATIVIDADE').count(), 0)

    def test_registrar_resposta_so_em_atendimento_e_com_permissao(self):
        at = self.abrir()
        with self.assertRaises(svc.TransicaoInvalida):
            svc.registrar_resposta(at, self.u)
        svc.assumir(at, self.u)
        with self.assertRaises(svc.SemPermissaoAtendimento):
            svc.registrar_resposta(at, self.atendente(self.imob_b))
        svc.registrar_resposta(at, self.u)
        ev = at.eventos.get(tipo=EventoAtendimentoWhatsApp.RESPOSTA_REGISTRADA)
        self.assertEqual((ev.usuario, ev.de_situacao, ev.para_situacao),
                         (self.u, 'EM_ATENDIMENTO', 'EM_ATENDIMENTO'))

    def test_registrar_resposta_pela_tela(self):
        at = self.abrir()
        svc.assumir(at, self.u)
        self.client.force_login(self.u)
        resp = self.client.get(reverse('notificacoes:atendimentos'))
        self.assertContains(resp, 'Em atendimento, aguardando a equipe')
        self.assertContains(resp, 'Registrar resposta ao comprador')
        self.client.post(reverse('notificacoes:atendimento_responder', args=[at.pk]))
        at.refresh_from_db()
        self.assertTrue(at.aguardando_comprador)
        resp = self.client.get(reverse('notificacoes:atendimentos'))
        self.assertContains(resp, 'Em atendimento, aguardando o comprador')
        # GET não altera; outra imobiliária dá 404
        self.assertEqual(self.client.get(
            reverse('notificacoes:atendimento_responder', args=[at.pk])).status_code, 405)
        at_b = self.abrir(imob=self.imob_b)
        self.assertEqual(self.client.post(
            reverse('notificacoes:atendimento_responder', args=[at_b.pk])).status_code, 404)


class TestSuperusuarioEAdminGlobal(Base):
    def test_staff_sem_acesso_nao_atende(self):
        staff = UserFactory(is_staff=True, is_superuser=False)
        at = self.abrir()
        self.assertFalse(svc.pode_atender(staff, self.imob_a.pk))
        with self.assertRaises(svc.SemPermissaoAtendimento):
            svc.assumir(at, staff)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(reverse('notificacoes:atendimentos')).status_code, 403)

    def test_superusuario_atende_em_todas(self):
        su = UserFactory(is_staff=False, is_superuser=True)
        at = self.abrir(imob=self.imob_b)
        svc.assumir(at, su)
        svc.encerrar(at, su)
        at.refresh_from_db()
        self.assertEqual(at.situacao, 'ENCERRADO')


def _menus(client, user):
    client.force_login(user)
    html = client.get(reverse('core:dashboard')).content.decode()
    i = html.index('id="mobile-sidenav"')
    sidenav = html[i:html.index('<!-- Navbar -->', i)]
    j = html.index('<!-- Dropdown Structures -->')
    dropdowns = html[j:html.index('<!-- Modal de Erro Global -->', j)]
    return html, sidenav, dropdowns


class TestMenuComunicacao(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse('notificacoes:atendimentos')
        self.href = f'href="{self.url}"'

    def _contador(self, menu):
        k = menu.index(self.href)
        trecho = menu[k:menu.index('</a>', k)]
        if 'badge-atendimentos' not in trecho:
            return 0
        return int(trecho.split('badge-atendimentos', 1)[1].split('>', 1)[1].split('<', 1)[0])

    def test_grupo_comunicacao_tem_os_quatro_itens(self):
        u = self.atendente(self.imob_a)
        _, sidenav, dropdowns = _menus(self.client, u)
        self.assertIn('Comunicação', sidenav)
        for menu in (sidenav, dropdowns):
            for rota in ('notificacoes:atendimentos', 'notificacoes:painel_mensagens',
                         'notificacoes:listar_regras', 'notificacoes:listar'):
                self.assertIn(f'href="{reverse(rota)}"', menu)
            self.assertIn('Atendimentos WhatsApp', menu)
            self.assertIn('Histórico de mensagens', menu)

    def test_sem_permissao_nao_ve_o_item(self):
        comum = AcessoUsuarioFactory(
            contabilidade=self.imob_a.contabilidade, imobiliaria=self.imob_a).usuario
        staff = UserFactory(is_staff=True, is_superuser=False)
        for user in (comum, staff):
            _, sidenav, dropdowns = _menus(self.client, user)
            self.assertNotIn(self.href, sidenav)
            self.assertNotIn(self.href, dropdowns)
            tela = next(t for t in TELAS if t.chave == 'atendimentos_whatsapp')
            self.assertFalse(pode_ver(user, tela))
            self.assertFalse([r for r in buscar_telas(user, 'atendimentos whatsapp')
                              if r['chave'] == 'atendimentos_whatsapp'])
            # O resto do grupo continua visível
            self.assertIn(f'href="{reverse("notificacoes:painel_mensagens")}"', sidenav)

    def test_superusuario_ve_e_conta_tudo(self):
        self.abrir(imob=self.imob_a)
        self.abrir(imob=self.imob_b)
        su = UserFactory(is_superuser=True)
        _, sidenav, dropdowns = _menus(self.client, su)
        self.assertEqual(self._contador(sidenav), 2)
        self.assertEqual(self._contador(dropdowns), 2)

    def test_contador_no_escopo_e_so_o_que_aguarda_resposta(self):
        u = self.atendente(self.imob_a)
        self.abrir()                                    # aguardando atendente → conta
        at2 = self.abrir(canal=self.canal_b)            # em atendimento, aguardando a equipe → conta
        svc.assumir(at2, u)
        at3 = self.abrir(numero='5531999990003')        # aguardando o comprador → não conta
        svc.assumir(at3, u)
        svc.registrar_resposta(at3, u)
        at4 = self.abrir(numero='5531999990004')        # encerrado → não conta
        svc.encerrar(at4, u, 'TESTE')
        self.abrir(imob=self.imob_b)                    # outra imobiliária → não conta
        self.assertEqual(svc.contar_aguardando_resposta(u), 2)
        _, sidenav, dropdowns = _menus(self.client, u)
        self.assertEqual(self._contador(sidenav), 2)
        self.assertEqual(self._contador(dropdowns), 2)

    def test_sem_pendencias_nao_mostra_contador(self):
        u = self.atendente(self.imob_a)
        _, sidenav, _ = _menus(self.client, u)
        self.assertIn(self.href, sidenav)
        self.assertEqual(self._contador(sidenav), 0)

    def test_busca_leva_ao_mesmo_destino(self):
        u = self.atendente(self.imob_a)
        achadas = [r for r in buscar_telas(u, 'atendimentos whatsapp')
                   if r['chave'] == 'atendimentos_whatsapp']
        self.assertEqual(achadas[0]['url'], self.url)
        self.assertEqual(achadas[0]['subtitulo'], 'Menu Comunicação')
