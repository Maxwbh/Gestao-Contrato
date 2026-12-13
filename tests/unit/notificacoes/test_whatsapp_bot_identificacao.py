"""
HU-19 — Identificação do comprador no chatbot WhatsApp.

O CPF só identifica o comprador quando o número do WhatsApp confere com o
celular/telefone cadastrado dele; a resposta de recusa não revela se o CPF
existe. Número compartilhado por mais de um comprador não identifica sozinho.
"""
from unittest.mock import MagicMock, patch

from django.test import TestCase

from notificacoes.models import SessaoConversaWhatsApp
from notificacoes.whatsapp_bot import WhatsAppBotService, _telefones_conferem
from tests.fixtures.factories import CompradorFactory


def _sessao(numero, estado=SessaoConversaWhatsApp.AGUARDA_CPF, dados=None):
    s = MagicMock(spec=SessaoConversaWhatsApp)
    s.numero_whatsapp = numero
    s.comprador = None
    s.comprador_id = None
    s.estado = estado
    s.dados = dados if dados is not None else {'tentativas': 0}
    s.MENU = SessaoConversaWhatsApp.MENU
    s.AGUARDA_CPF = SessaoConversaWhatsApp.AGUARDA_CPF
    return s


class TestTelefonesConferem(TestCase):
    def test_mesmo_numero_com_e_sem_ddi_e_formatacao(self):
        self.assertTrue(_telefones_conferem('5531999990001', '(31) 99999-0001'))

    def test_tolera_nono_digito_omitido(self):
        self.assertTrue(_telefones_conferem('553199990001', '(31) 99999-0001'))

    def test_ddd_diferente_nao_confere(self):
        self.assertFalse(_telefones_conferem('5511999990001', '(31) 99999-0001'))

    def test_numero_diferente_nao_confere(self):
        self.assertFalse(_telefones_conferem('5531999990002', '(31) 99999-0001'))

    def test_cadastro_vazio_nao_confere(self):
        self.assertFalse(_telefones_conferem('5531999990001', ''))
        self.assertFalse(_telefones_conferem('5531999990001', None))


class TestIdentificacaoPorCpf(TestCase):
    def setUp(self):
        self.bot = WhatsAppBotService()
        self.config = MagicMock()
        self.respostas = []
        patcher = patch.object(
            WhatsAppBotService, '_responder',
            side_effect=lambda tel, txt, cfg: self.respostas.append(txt),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.vitima = CompradorFactory(
            cpf='123.456.789-01', celular='(31) 99999-0001', telefone='',
        )

    def test_cpf_de_outra_pessoa_nao_identifica(self):
        sessao = _sessao('5521988887777')
        self.bot._fluxo_aguarda_cpf(sessao, '12345678901', 'text', self.config)

        self.assertIsNone(sessao.comprador)
        self.assertNotEqual(sessao.estado, SessaoConversaWhatsApp.MENU)
        self.assertEqual(sessao.dados['tentativas'], 1)

    def test_recusa_nao_revela_se_cpf_existe(self):
        sessao_existe = _sessao('5521988887777')
        self.bot._fluxo_aguarda_cpf(sessao_existe, '12345678901', 'text', self.config)
        resposta_existe = self.respostas[-1]

        sessao_inexiste = _sessao('5521988887777')
        self.bot._fluxo_aguarda_cpf(sessao_inexiste, '98765432100', 'text', self.config)
        resposta_inexiste = self.respostas[-1]

        self.assertEqual(resposta_existe, resposta_inexiste)
        self.assertNotIn('não encontrado', resposta_existe.lower())

    def test_ultima_tentativa_orienta_procurar_imobiliaria(self):
        sessao = _sessao('5521988887777', dados={'tentativas': 2})
        self.bot._fluxo_aguarda_cpf(sessao, '12345678901', 'text', self.config)

        sessao.encerrar.assert_called_once()
        self.assertIn('imobiliária', self.respostas[-1])

    def test_cpf_com_numero_cadastrado_identifica(self):
        sessao = _sessao('553199990001')  # WhatsApp sem o 9º dígito
        with patch.object(self.bot, '_menu_principal'):
            self.bot._fluxo_aguarda_cpf(sessao, '123.456.789-01', 'text', self.config)

        self.assertEqual(sessao.comprador, self.vitima)
        self.assertEqual(sessao.estado, SessaoConversaWhatsApp.MENU)

    def test_cpf_confere_pelo_telefone_fixo(self):
        comp = CompradorFactory(cpf='111.222.333-44', celular='', telefone='3132990001')
        self.assertEqual(self.bot._identificar_por_cpf('11122233344', '553132990001'), comp)


class TestIdentificacaoPorTelefoneAmbigua(TestCase):
    def setUp(self):
        self.bot = WhatsAppBotService()

    def test_numero_de_dois_compradores_nao_identifica(self):
        CompradorFactory(celular='31977770001')
        CompradorFactory(celular='31977770001')
        self.assertIsNone(self.bot._identificar_por_telefone('5531977770001'))

    def test_numero_em_celular_de_um_e_telefone_de_outro_nao_identifica(self):
        CompradorFactory(celular='31977770002', telefone='')
        CompradorFactory(celular='31911112222', telefone='31977770002')
        self.assertIsNone(self.bot._identificar_por_telefone('5531977770002'))

    def test_numero_unico_identifica(self):
        comp = CompradorFactory(celular='31977770003')
        self.assertEqual(self.bot._identificar_por_telefone('5531977770003'), comp)
