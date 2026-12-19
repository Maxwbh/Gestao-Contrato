"""
Robô do WhatsApp — D40 (2ª via do boleto registrado no banco usa o título
registrado) e warm-up do Cobrança_API antes do pedido da 2ª via.

Nenhum teste depende da hora do dia (datas relativas a `timezone.localdate()`).
"""
from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from financeiro.models import StatusBoleto, TipoParcela
from financeiro.services import aquecimento_cobranca_api as aquecimento
from financeiro.services.boleto_api_client import BoletoApiClient
from financeiro.services.boleto_service import BoletoService
from notificacoes.models import SessaoConversaWhatsApp
from notificacoes.whatsapp_bot import WhatsAppBotService
from tests.fixtures.factories import (
    CompradorFactory, ContaBancariaApiFactory, ContaBancariaFactory, ContratoFactory,
    ImobiliariaFactory, ImovelFactory,
)

pytestmark = pytest.mark.django_db

LINHA = '33690.00009 00000.000000 00000.000000 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-registrado'
PDF_REGISTRADO = b'%PDF-1.4 titulo registrado'


def _config_wa():
    cfg = MagicMock()
    cfg.provedor = 'EVOLUTION'
    return cfg


@pytest.fixture
def base(db):
    imobiliaria = ImobiliariaFactory()
    offline = ContaBancariaFactory(imobiliaria=imobiliaria, principal=True)
    registrada = ContaBancariaApiFactory(imobiliaria=imobiliaria, banco='336', provider='c6',
                                         principal=False)
    comprador = CompradorFactory()
    contrato = ContratoFactory(comprador=comprador, imovel=ImovelFactory(imobiliaria=imobiliaria))
    parcela = contrato.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).order_by(
        'numero_parcela').first()
    parcela.data_vencimento = timezone.localdate() - timedelta(days=15)
    parcela.save()
    sessao = MagicMock(spec=SessaoConversaWhatsApp)
    sessao.numero_whatsapp = '5531999990001'
    sessao.comprador = comprador
    sessao.dados = {}
    sessao.MENU = SessaoConversaWhatsApp.MENU
    sessao.AGUARDA_SELECAO_BOLETO = SessaoConversaWhatsApp.AGUARDA_SELECAO_BOLETO
    return {'offline': offline, 'registrada': registrada, 'parcela': parcela,
            'contrato': contrato, 'sessao': sessao}


@pytest.fixture
def bot():
    b = WhatsAppBotService()
    b.respostas = []
    b.pdfs = []
    with patch.object(WhatsAppBotService, '_responder',
                      side_effect=lambda tel, txt, cfg: b.respostas.append(txt)), \
            patch.object(WhatsAppBotService, '_enviar_pdf',
                         side_effect=lambda tel, pdf, nome, cfg, **kw: b.pdfs.append((pdf, kw))):
        yield b


def _registrar(parcela, conta, pdf=PDF_REGISTRADO):
    parcela.conta_bancaria = conta
    parcela.provider = conta.provider
    parcela.cobranca_id = 'cob-wa'
    parcela.nosso_numero = '5151'
    parcela.status_boleto = StatusBoleto.REGISTRADO
    parcela.linha_digitavel = LINHA
    parcela.pix_copia_cola = PIX
    parcela.valor_boleto = parcela.valor_atual
    parcela.boleto_pdf_db = pdf
    parcela.save()
    return parcela


class TestSegundaViaPeloWhatsApp:
    def test_registrado_envia_o_titulo_sem_2a_via_local(self, bot, base):
        p = _registrar(base['parcela'], base['registrada'])
        with patch.object(BoletoService, 'gerar_segunda_via') as sv:
            bot._enviar_2a_via_parcela(base['sessao'], p.pk, _config_wa())
        sv.assert_not_called()
        texto = bot.respostas[-1]
        assert 'registrado no banco' in texto
        assert 'acrescenta a multa e os juros' in texto
        assert LINHA in texto and PIX in texto
        assert 'só informação' in texto
        assert bot.pdfs and bot.pdfs[0][0] == PDF_REGISTRADO

    def test_registrado_sem_pdf_consulta_com_tempos_curtos(self, bot, base):
        p = _registrar(base['parcela'], base['registrada'], pdf=None)
        visto = {}

        def consultar(cli, cobranca_id, tenant_id, provider, bapi_token=None):
            visto.update(teto=cli.limite_total, cobranca_id=cobranca_id)
            return {'sucesso': True, 'pdf_content': b'%PDF-c'}

        with patch.object(BoletoService, 'gerar_segunda_via') as sv, \
                patch.object(BoletoApiClient, 'consultar_cobranca', autospec=True,
                             side_effect=consultar):
            bot._enviar_2a_via_parcela(base['sessao'], p.pk, _config_wa())
        sv.assert_not_called()
        assert visto['cobranca_id'] == 'cob-wa' and visto['teto'] < 120
        assert bot.pdfs[0][0] == b'%PDF-c'

    def test_offline_mantem_a_2a_via_local(self, bot, base):
        p = base['parcela']
        p.conta_bancaria = base['offline']
        p.nosso_numero = '12'
        p.status_boleto = StatusBoleto.GERADO
        p.save()
        with patch.object(BoletoService, 'gerar_segunda_via',
                          return_value={'sucesso': True, 'pdf_content': b'%PDF-sv'}) as sv:
            bot._enviar_2a_via_parcela(base['sessao'], p.pk, _config_wa())
        sv.assert_called_once()
        assert '2ª Via' in bot.respostas[-1]
        assert bot.pdfs[0][0] == b'%PDF-sv'


class TestWarmUpNoWhatsApp:
    def test_listar_para_2a_via_acorda_o_motor(self, bot, base, settings):
        settings.COBRANCA_API_AQUECIMENTO = True
        settings.BOLETO_API_URL = 'https://registrado.cobranca.test'
        settings.BOLETO_API_HEALTH_PATH = ''
        _registrar(base['parcela'], base['registrada'])
        with patch.object(bot, '_exigir_contrato', return_value=base['contrato']), \
                patch.object(aquecimento, 'aquecer', return_value=True) as aq:
            bot._iniciar_2a_via(base['sessao'], _config_wa())
        assert 'https://registrado.cobranca.test/' in [c.args[0] for c in aq.call_args_list]

    def test_falha_no_warm_up_nao_interrompe_a_conversa(self, bot, base, settings):
        settings.COBRANCA_API_AQUECIMENTO = True
        with patch.object(bot, '_exigir_contrato', return_value=base['contrato']), \
                patch.object(aquecimento, 'urls_dos_motores', side_effect=RuntimeError('x')):
            bot._iniciar_atraso(base['sessao'], _config_wa())
        assert 'Boletos em Atraso' in bot.respostas[-1]
