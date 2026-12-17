"""
HU-19 — Pedido de atendimento sem duplicidade, escolha do contrato e
reaproveitamento das respostas já dadas na conversa.

Usa sessões reais (banco) e passa pelo ponto de entrada ``processar``.
"""
import datetime
from unittest.mock import MagicMock, patch

from django.core import mail
from django.test import TestCase
from django.utils import timezone

from notificacoes.models import SessaoConversaWhatsApp
from notificacoes.whatsapp_bot import WhatsAppBotService
from tests.fixtures.factories import (
    CompradorFactory, ContratoFactory, ImobiliariaFactory, ImovelFactory,
)

NUMERO = '5531999990001'


class BotRealTestCase(TestCase):
    def setUp(self):
        self.bot = WhatsAppBotService()
        self.config = MagicMock(provedor='EVOLUTION', instancia='inst01')
        self.respostas = []
        patcher = patch.object(
            WhatsAppBotService, '_responder',
            side_effect=lambda tel, txt, cfg: self.respostas.append(txt),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.imob = ImobiliariaFactory(email='imob@exemplo.com')
        self.comprador = CompradorFactory(
            cpf='123.456.789-01', celular='31999990001', telefone='')

    def contrato(self, numero):
        return ContratoFactory(
            comprador=self.comprador, numero_contrato=numero,
            imovel=ImovelFactory(imobiliaria=self.imob))

    def enviar(self, texto, tipo='text'):
        self.bot.processar(NUMERO, texto, tipo, self.config)
        return self.respostas[-1] if self.respostas else ''

    def sessao(self):
        return SessaoConversaWhatsApp.objects.get(numero_whatsapp=NUMERO, ativo=True)


class TestPedidoDeAtendimentoUnico(BotRealTestCase):
    def test_pedir_duas_vezes_abre_um_unico_pedido(self):
        """D35: depois do pedido o robô fica pausado; o 2º "0" só fica registrado."""
        from notificacoes.models import AtendimentoWhatsApp
        self.contrato('CT-001')
        self.enviar('oi')
        primeira = self.enviar('0')
        qtd = len(self.respostas)
        self.enviar('0')

        self.assertIn('Pedido de atendimento registrado', primeira)
        self.assertEqual(len(self.respostas), qtd)     # robô pausado: sem resposta
        self.assertEqual(len(mail.outbox), 1)          # a imobiliária é avisada uma vez
        self.assertIn('CT-001', mail.outbox[0].body)
        self.assertTrue(self.sessao().dados.get('atendimento_solicitado_em'))
        at = AtendimentoWhatsApp.objects.get()
        self.assertEqual(at.situacao, 'AGUARDANDO')
        self.assertEqual(list(at.mensagens.values_list('texto', flat=True)), ['0'])

    def test_com_pedido_aberto_o_robo_nao_responde_a_nada(self):
        self.contrato('CT-001')
        self.enviar('oi')
        self.enviar('0')
        qtd = len(self.respostas)
        for texto in ('1', 'voltar', 'menu', 'atendente'):
            self.enviar(texto)
        self.assertEqual(len(self.respostas), qtd)
        self.assertEqual(len(mail.outbox), 1)

    def test_pedido_na_sessao_concorrente_nao_duplica(self):
        """Duas mensagens com a mesma sessão carregada antes do primeiro pedido."""
        self.contrato('CT-001')
        self.enviar('oi')
        copia = self.sessao()
        self.enviar('0')
        self.bot._chamar_atendente(copia, self.config)   # cópia ainda sem o pedido
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('já está registrado', self.respostas[-1])


class TestEscolhaDoContrato(BotRealTestCase):
    def test_com_dois_contratos_pergunta_e_lista_so_o_escolhido(self):
        self.contrato('CT-001')
        c2 = self.contrato('CT-002')
        self.enviar('oi')
        pergunta = self.enviar('1')
        self.assertIn('mais de um contrato', pergunta)
        self.assertIn('CT-001', pergunta)
        self.assertIn('CT-002', pergunta)

        self.enviar('2')
        lista = self.respostas[-1]
        self.assertIn('CT-002', lista)
        self.assertNotIn('CT-001', lista)
        ids = self.sessao().dados['parcelas_ids']
        self.assertTrue(ids)
        self.assertEqual(set(c2.parcelas.filter(pk__in=ids).values_list('pk', flat=True)), set(ids))

    def test_contrato_escolhido_e_lembrado_e_pode_ser_trocado(self):
        self.contrato('CT-001')
        self.contrato('CT-002')
        self.enviar('oi')
        self.enviar('1')
        self.enviar('2')                  # escolhe CT-002 e lista boletos
        self.enviar('menu')
        menu = self.respostas[-1]
        self.assertIn('Contrato CT-002', menu)
        self.assertIn('5️⃣', menu)
        # segunda lista não pergunta de novo
        lista = self.enviar('2')
        self.assertNotIn('mais de um contrato', lista)
        # trocar de contrato
        self.enviar('menu')
        pergunta = self.enviar('5')
        self.assertIn('mais de um contrato', pergunta)
        self.enviar('1')
        self.assertIn('Contrato CT-001', self.respostas[-1])

    def test_um_contrato_nao_pergunta_e_mostra_o_contrato(self):
        self.contrato('CT-001')
        self.enviar('oi')
        lista = self.enviar('1')
        self.assertIn('CT-001', lista)
        self.assertNotIn('5️⃣', self.respostas[0])

    def test_resumo_mostra_o_numero_do_contrato(self):
        c = self.contrato('CT-777')
        self.enviar('oi')
        resumo = self.enviar('4')
        self.assertIn('CT-777', resumo)
        self.assertNotIn(f'#{c.pk}', resumo)


class TestReaproveitaRespostas(BotRealTestCase):
    def _expirar(self):
        SessaoConversaWhatsApp.objects.filter(numero_whatsapp=NUMERO).update(
            atualizado_em=timezone.now() - datetime.timedelta(minutes=25))

    def test_apos_inatividade_volta_ao_menu_sem_pedir_cpf_e_lembra_o_contrato(self):
        # Número compartilhado: só o CPF identifica.
        CompradorFactory(celular='31999990001', telefone='')
        self.contrato('CT-001')
        self.contrato('CT-002')
        self.assertIn('CPF', self.enviar('oi'))
        self.enviar('12345678901')
        self.enviar('1')
        self.enviar('2')                 # escolhe CT-002

        self._expirar()
        self.assertIn('expirou', self.enviar('1'))
        menu = self.enviar('oi')
        self.assertNotIn('CPF', menu)
        self.assertIn('Contrato CT-002', menu)
        self.assertEqual(self.sessao().estado, SessaoConversaWhatsApp.MENU)

    def test_numero_que_deixou_de_conferir_pede_cpf_de_novo(self):
        self.contrato('CT-001')
        self.enviar('oi')                # identificado pelo telefone
        self.comprador.celular = '(31) 98888-0000'
        self.comprador.save()
        self._expirar()
        self.enviar('oi')                # aviso de inatividade
        self.assertIn('CPF', self.enviar('oi'))
