"""
D33 / HU-13 — prazo dos links públicos de boleto (bug 33 da conferência).

| Situação                                | Regra                                                   |
|-----------------------------------------|---------------------------------------------------------|
| Boleto individual                       | vale até max(geração + 90 dias, vencimento + 90 dias)   |
| Lote, carnê e geração mensal            | a mesma regra, por parcela                              |
| 2ª via com substituição (reemissão)     | invalida o link anterior e gera outro                   |
| Parcela paga                            | invalida imediatamente                                  |
| Boleto cancelado                        | invalida imediatamente                                  |
| Contrato cancelado                      | invalida imediatamente                                  |

Link inexistente, vencido ou invalidado: a mesma resposta (404, sem dados).
"""
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from contratos.models import StatusContrato
from financeiro.models import StatusBoleto, StatusCobranca
from financeiro.services.boleto_publico import (
    calcular_expiracao_link,
    expiracao_efetiva_link,
    link_publico_valido,
)
from tests.fixtures.factories import (
    ContaBancariaApiFactory,
    ContaBancariaFactory,
    ContratoFactory,
)

pytestmark = pytest.mark.django_db

PDF = b'%PDF-1.4 boleto'
LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'


@pytest.fixture(autouse=True)
def _limpa_limite_de_acessos():
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


def _fim_do_dia(d):
    return timezone.make_aware(datetime.combine(d, time(23, 59, 59)))


def _resultado_cnab(nn='NN1'):
    return {
        'sucesso': True, 'nosso_numero': nn, 'nosso_numero_formatado': nn,
        'nosso_numero_dv': '', 'linha_digitavel': LINHA, 'codigo_barras': 'C',
        'valor': Decimal('1000.00'), 'pdf_content': PDF,
        'pix_copia_cola': '', 'pix_qrcode': '',
    }


@pytest.fixture
def contrato_conta():
    contrato = ContratoFactory()
    conta = ContaBancariaFactory(imobiliaria=contrato.imobiliaria, provider='pycobranca')
    return contrato, conta


def _primeira(contrato):
    return contrato.parcelas.order_by('numero_parcela').first()


def _emitida(parcela, venc, gerada_em=None, expira=None):
    """Parcela com boleto emitido, gravada direto (sem passar pela geração)."""
    parcela.data_vencimento = venc
    parcela.nosso_numero = '00001'
    parcela.status_boleto = StatusBoleto.GERADO
    parcela.linha_digitavel = LINHA
    parcela.boleto_pdf_db = PDF
    parcela.data_geracao_boleto = gerada_em
    parcela.token_expira_em = expira
    parcela.save()
    return parcela


def _gerar_cnab(parcela, conta, force=False):
    with patch('financeiro.services.boleto_service.BoletoService.gerar_boleto',
               return_value=_resultado_cnab()):
        r = parcela.gerar_boleto(conta_bancaria=conta, force=force, enviar_email=False)
    assert r['sucesso']
    parcela.refresh_from_db()
    return parcela


# ---------------------------------------------------------------------------
# Regra única
# ---------------------------------------------------------------------------

class TestRegra:
    def test_vale_o_que_ocorrer_por_ultimo(self, contrato_conta):
        p = _primeira(contrato_conta[0])
        p.data_vencimento = date(2026, 3, 10)
        # vencimento + 90 é posterior
        assert calcular_expiracao_link(p, date(2026, 1, 5)) == _fim_do_dia(date(2026, 6, 8))
        # geração + 90 é posterior (boleto de parcela já vencida)
        assert calcular_expiracao_link(p, date(2026, 5, 1)) == _fim_do_dia(date(2026, 7, 30))

    def test_carne_anual_dezembro_gerado_em_janeiro(self, contrato_conta):
        """Parcela de dezembro gerada em janeiro vale até 90 dias após o vencimento."""
        p = _primeira(contrato_conta[0])
        p.data_vencimento = date(2026, 12, 10)
        expira = calcular_expiracao_link(p, datetime(2026, 1, 10, 9, 0, tzinfo=timezone.get_current_timezone()))
        assert expira == _fim_do_dia(date(2027, 3, 10))
        p.token_expira_em = expira
        assert link_publico_valido(p, agora=_fim_do_dia(date(2026, 12, 9)))
        assert link_publico_valido(p, agora=_fim_do_dia(date(2027, 3, 10)))
        assert not link_publico_valido(p, agora=_fim_do_dia(date(2027, 3, 11)))


# ---------------------------------------------------------------------------
# Origens: todas aplicam a regra, por parcela
# ---------------------------------------------------------------------------

class TestOrigens:
    def test_individual_cnab(self, contrato_conta):
        contrato, conta = contrato_conta
        p = _primeira(contrato)
        p.data_vencimento = timezone.localdate() + timedelta(days=20)
        p.save()
        _gerar_cnab(p, conta)
        assert p.token_expira_em == _fim_do_dia(p.data_vencimento + timedelta(days=90))

    def test_carne_anual_geracao_do_contrato(self, contrato_conta):
        """Carnê/geração de todas as parcelas: cada uma com o seu prazo (bug 33)."""
        contrato, conta = contrato_conta
        parcelas = list(contrato.parcelas.order_by('numero_parcela'))
        hoje = timezone.localdate()
        for i, p in enumerate(parcelas):
            p.data_vencimento = hoje + timedelta(days=30 * (i + 1))
            p.save(update_fields=['data_vencimento'])
        with patch('financeiro.services.boleto_service.BoletoService.gerar_boleto',
                   side_effect=lambda parcela, conta: _resultado_cnab(f'NN{parcela.pk}')):
            contrato.gerar_boletos_parcelas(conta_bancaria=conta)
        for p in contrato.parcelas.order_by('numero_parcela'):
            assert p.token_expira_em == _fim_do_dia(p.data_vencimento + timedelta(days=90))
        ultima = contrato.parcelas.order_by('-numero_parcela').first()
        assert ultima.data_vencimento > hoje + timedelta(days=300)
        # A de dezembro continua válida depois de 90 dias da geração.
        assert link_publico_valido(ultima, agora=timezone.now() + timedelta(days=200))

    def test_geracao_mensal_automatica(self, contrato_conta):
        from financeiro.tasks import gerar_boletos_automaticos
        contrato, conta = contrato_conta
        hoje = timezone.localdate()
        prox = (hoje.replace(day=1) + timedelta(days=32)).replace(day=15)
        p = _primeira(contrato)
        p.data_vencimento = prox
        p.save(update_fields=['data_vencimento'])
        contrato.parcelas.exclude(pk=p.pk).update(data_vencimento=prox + timedelta(days=400))
        with patch('financeiro.services.boleto_service.BoletoService.gerar_boleto',
                   return_value=_resultado_cnab()), \
             patch('notificacoes.boleto_notificacao.BoletoNotificacaoService.agendar_notificacao_boleto_criado',
                   return_value={}):
            res = gerar_boletos_automaticos()
        assert res['gerados'] == 1
        p.refresh_from_db()
        assert p.token_expira_em == _fim_do_dia(prox + timedelta(days=90))

    def test_lote_multi_cnab(self, contrato_conta):
        from financeiro.services.boleto_service import BoletoService
        contrato, conta = contrato_conta
        parcelas = list(contrato.parcelas.order_by('numero_parcela')[:3])
        resp = MagicMock(status_code=200, content=PDF, headers={})
        resp.json.side_effect = ValueError('binário')
        service = BoletoService()
        with patch('financeiro.services.boleto_service.requests.post', return_value=resp), \
             patch.object(service, '_get_banco_brcobranca', return_value='banco_brasil'), \
             patch.object(service, '_montar_dados_boleto',
                          side_effect=lambda p, c: ({'nosso_numero': f'{p.pk:010d}'}, p.pk)):
            r = service.gerar_boletos_lote([(p, conta) for p in parcelas])
        assert r.get('gerados') == 3, r
        for p in parcelas:
            p.refresh_from_db()
            assert p.status_boleto == StatusBoleto.GERADO
            assert p.token_expira_em == _fim_do_dia(p.data_vencimento + timedelta(days=90))

    def test_individual_boleto_api(self):
        contrato = ContratoFactory()
        conta = ContaBancariaApiFactory(imobiliaria=contrato.imobiliaria)
        p = _primeira(contrato)
        with patch('financeiro.services.boleto_api_client.BoletoApiClient.registrar_cobranca',
                   return_value={'sucesso': True, 'cobranca_id': 'cob-1', 'nosso_numero': '1',
                                 'linha_digitavel': LINHA, 'codigo_barras': 'C'}):
            p.gerar_boleto(conta_bancaria=conta, enviar_email=False)
        p.refresh_from_db()
        assert p.status_boleto == StatusBoleto.REGISTRADO
        assert p.token_expira_em == _fim_do_dia(p.data_vencimento + timedelta(days=90))

    def test_carne_boleto_api(self):
        from financeiro.services.carne_service import _gerar_carne_via_boleto_api
        contrato = ContratoFactory()
        conta = ContaBancariaApiFactory(imobiliaria=contrato.imobiliaria)
        parcelas = list(contrato.parcelas.order_by('numero_parcela')[:2])
        cobs = [{'cobranca_id': f'c{p.pk}', 'nosso_numero': str(p.pk), 'linha_digitavel': LINHA}
                for p in parcelas]
        with patch('financeiro.services.boleto_api_client.BoletoApiClient.gerar_carne',
                   return_value={'sucesso': True, 'cobrancas': cobs, 'carne_pdf_content': PDF}):
            _gerar_carne_via_boleto_api(parcelas, contrato, conta)
        for p in parcelas:
            p.refresh_from_db()
            assert p.token_expira_em == _fim_do_dia(p.data_vencimento + timedelta(days=90))


# ---------------------------------------------------------------------------
# Invalidação
# ---------------------------------------------------------------------------

class TestInvalidacao:
    def test_reemissao_substitui_o_link(self, client, contrato_conta):
        contrato, conta = contrato_conta
        p = _gerar_cnab(_primeira(contrato), conta)
        antigo = p.get_link_publico()
        assert client.get(antigo).status_code == 200

        _gerar_cnab(p, conta, force=True)
        novo = p.get_link_publico()
        assert novo != antigo
        assert client.get(antigo).status_code == 404
        assert client.get(antigo + 'download/').status_code == 404
        assert client.get(novo).status_code == 200

    def test_primeira_emissao_mantem_o_token(self, contrato_conta):
        contrato, conta = contrato_conta
        p = _primeira(contrato)
        token = p.token_publico
        _gerar_cnab(p, conta)
        assert p.token_publico == token

    def test_emitir_depois_de_cancelado_gera_link_novo(self, client, contrato_conta):
        contrato, conta = contrato_conta
        p = _gerar_cnab(_primeira(contrato), conta)
        p.cancelar_boleto('teste')
        cancelado = p.get_link_publico()
        _gerar_cnab(p, conta, force=True)
        assert p.get_link_publico() != cancelado
        assert client.get(cancelado).status_code == 404

    def test_pagamento_troca_o_token(self, client, contrato_conta):
        contrato, conta = contrato_conta
        p = _gerar_cnab(_primeira(contrato), conta)
        antigo = p.get_link_publico()
        p.registrar_pagamento(p.valor_atual)
        assert p.get_link_publico() != antigo
        assert client.get(antigo).status_code == 404
        # Estorno não reativa o link antigo.
        p.cancelar_pagamento()
        assert client.get(antigo).status_code == 404

    def test_cancelar_boleto_troca_o_token(self, client, contrato_conta):
        contrato, conta = contrato_conta
        p = _gerar_cnab(_primeira(contrato), conta)
        antigo = p.get_link_publico()
        assert p.cancelar_boleto('teste')
        assert client.get(antigo).status_code == 404

    def test_cancelar_contrato_troca_os_tokens(self, client, contrato_conta):
        from core.hashids_utils import encode_id
        from tests.fixtures.factories import SuperUserFactory
        contrato, conta = contrato_conta
        p = _gerar_cnab(_primeira(contrato), conta)
        antigo = p.get_link_publico()
        client.force_login(SuperUserFactory())
        client.post(f'/contratos/{encode_id(contrato.pk)}/excluir/')
        contrato.refresh_from_db()
        assert contrato.status == StatusContrato.CANCELADO
        client.logout()
        assert client.get(antigo).status_code == 404

    # Validação no acesso: não depende de cada caminho de baixa.

    @pytest.mark.parametrize('estado', ['pago', 'boleto_pago', 'liquidada', 'cancelado',
                                        'baixado', 'cobranca_baixada', 'contrato_cancelado'])
    def test_estado_atual_invalida_no_acesso(self, client, contrato_conta, estado):
        contrato, _ = contrato_conta
        p = _emitida(_primeira(contrato), timezone.localdate() + timedelta(days=10))
        url = p.get_link_publico()
        assert client.get(url).status_code == 200
        campos = {
            'pago': {'pago': True},
            'boleto_pago': {'status_boleto': StatusBoleto.PAGO},
            'liquidada': {'status_cobranca': StatusCobranca.LIQUIDADA},
            'cancelado': {'status_boleto': StatusBoleto.CANCELADO},
            'baixado': {'status_boleto': StatusBoleto.BAIXADO},
            'cobranca_baixada': {'status_cobranca': StatusCobranca.BAIXADA},
        }
        if estado == 'contrato_cancelado':
            type(contrato).objects.filter(pk=contrato.pk).update(status=StatusContrato.CANCELADO)
        else:
            type(p).objects.filter(pk=p.pk).update(**campos[estado])
        assert client.get(url).status_code == 404
        assert client.get(url + 'download/').status_code == 404


# ---------------------------------------------------------------------------
# Prazo vencido e links emitidos antes da D33
# ---------------------------------------------------------------------------

class TestPrazo:
    def test_link_vencido(self, client, contrato_conta):
        hoje = timezone.localdate()
        venc = hoje - timedelta(days=100)
        p = _emitida(_primeira(contrato_conta[0]), venc,
                     gerada_em=timezone.now() - timedelta(days=130),
                     expira=_fim_do_dia(venc + timedelta(days=90)))
        assert client.get(p.get_link_publico()).status_code == 404
        assert client.get(p.get_link_publico() + 'download/').status_code == 404

    def test_legado_sem_prazo_aplica_a_regra_pela_geracao(self, client, contrato_conta):
        hoje = timezone.localdate()
        p = _emitida(_primeira(contrato_conta[0]), hoje - timedelta(days=150),
                     gerada_em=timezone.now() - timedelta(days=200), expira=None)
        assert client.get(p.get_link_publico()).status_code == 404

    def test_legado_sem_prazo_ainda_no_prazo(self, client, contrato_conta):
        hoje = timezone.localdate()
        p = _emitida(_primeira(contrato_conta[0]), hoje - timedelta(days=30),
                     gerada_em=timezone.now() - timedelta(days=60), expira=None)
        assert client.get(p.get_link_publico()).status_code == 200

    def test_legado_com_90_dias_so_da_geracao_ganha_o_prazo_do_vencimento(self, contrato_conta):
        """Antes da D33 a individual gravava geração + 90; o vencimento + 90 prevalece."""
        hoje = timezone.localdate()
        venc = hoje + timedelta(days=200)
        p = _emitida(_primeira(contrato_conta[0]), venc,
                     gerada_em=timezone.now() - timedelta(days=100),
                     expira=timezone.now() - timedelta(days=10))
        assert expiracao_efetiva_link(p) == _fim_do_dia(venc + timedelta(days=90))
        assert link_publico_valido(p)

    def test_validade_bancaria_nao_conta(self, client, contrato_conta):
        """Boleto vencido (no banco) com link no prazo continua acessível."""
        hoje = timezone.localdate()
        p = _emitida(_primeira(contrato_conta[0]), hoje - timedelta(days=5),
                     gerada_em=timezone.now() - timedelta(days=40))
        p.status_boleto = StatusBoleto.VENCIDO
        p.save(update_fields=['status_boleto'])
        assert client.get(p.get_link_publico()).status_code == 200


# ---------------------------------------------------------------------------
# Resposta única
# ---------------------------------------------------------------------------

class TestRespostaUnica:
    def test_inexistente_vencido_e_invalidado_respondem_igual(self, client, contrato_conta):
        contrato, _ = contrato_conta
        hoje = timezone.localdate()
        vencido = _emitida(_primeira(contrato), hoje - timedelta(days=200),
                           gerada_em=timezone.now() - timedelta(days=230))
        pago = _emitida(contrato.parcelas.order_by('numero_parcela')[1], hoje + timedelta(days=5))
        type(pago).objects.filter(pk=pago.pk).update(pago=True, status_boleto=StatusBoleto.PAGO)

        respostas = [
            client.get(f'/b/{uuid.uuid4()}/'),
            client.get(vencido.get_link_publico()),
            client.get(pago.get_link_publico()),
        ]
        assert {r.status_code for r in respostas} == {404}
        assert len({r.content for r in respostas}) == 1
        html = respostas[0].content.decode()
        assert 'Este link de boleto não está mais disponível' in html
        assert 'Portal do Comprador' in html
        assert 'imobiliária' in html
        for r in respostas:
            assert r['Cache-Control'] == 'private, no-store'
            assert 'noindex' in r['X-Robots-Tag']
        for texto in (contrato.comprador.nome, contrato.imobiliaria.nome, LINHA,
                      'já está paga', 'cancelado'):
            assert texto not in html

        downloads = [
            client.get(f'/b/{uuid.uuid4()}/download/'),
            client.get(vencido.get_link_publico() + 'download/'),
            client.get(pago.get_link_publico() + 'download/'),
        ]
        assert {r.status_code for r in downloads} == {404}
        assert len({r.content for r in downloads}) == 1
