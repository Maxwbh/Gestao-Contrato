"""
Testes — Seção 18: Simulador de Antecipação (R-01, R-02, R-03)

Cenários:
  1  GET → renderiza formulário com parcelas disponíveis
  2  POST preview → calcula economia sem persistir
  3  POST preview sem parcelas selecionadas → preview vazio
  4  POST aplicar → quita parcelas com desconto + HistoricoPagamento.antecipado=True
  5  POST aplicar → desconto 0% → valor_pago == valor_atual
  6  POST aplicar → desconto 100% → valor_pago == 0
  7  Parcelas já pagas não aparecem na lista
  8  Parcelas INTERMEDIARIA não aparecem na lista
  9  Após aplicar → redireciona para detalhe do contrato
 10  Desconto fora de 0–100% → rejeitado com mensagem, nada gravado (HU-09 CT-04)
 11  Prévia em JSON (tabela da esquerda) com centavos; aplicar confere com a prévia
"""
import pytest
from decimal import Decimal
from datetime import date, timedelta

from django.test import Client
from django.urls import reverse
from financeiro.models import TipoParcela
from core.hashids_utils import encode_id


@pytest.fixture
def usuario(db, django_user_model):
    return django_user_model.objects.create_user(
        username='sim_user', password='pass123', is_staff=True, is_superuser=True
    )


@pytest.fixture
def cli(usuario):
    c = Client()
    c.login(username='sim_user', password='pass123')
    return c


@pytest.fixture
def contrato_com_parcelas(db):
    from tests.fixtures.factories import (
        ImobiliariaFactory, ImovelFactory, CompradorFactory
    )
    from contratos.models import Contrato, StatusContrato, TipoCorrecao, TipoAmortizacao

    imob = ImobiliariaFactory()
    imovel = ImovelFactory(imobiliaria=imob)
    comprador = CompradorFactory()

    contrato = Contrato.objects.create(
        imobiliaria=imob,
        imovel=imovel,
        comprador=comprador,
        numero_contrato='CTR-SIM-001',
        data_contrato=date.today() - timedelta(days=90),
        data_primeiro_vencimento=date.today() - timedelta(days=60),
        valor_total=Decimal('60000.00'),
        valor_entrada=Decimal('10000.00'),
        numero_parcelas=6,
        dia_vencimento=5,
        tipo_amortizacao=TipoAmortizacao.PRICE,
        tipo_correcao=TipoCorrecao.FIXO,
        percentual_juros_mora=Decimal('1.00'),
        percentual_multa=Decimal('2.00'),
        prazo_reajuste_meses=12,
        status=StatusContrato.ATIVO,
    )
    if not contrato.parcelas.exists():
        contrato.gerar_parcelas()
    return contrato


def _url(contrato_id):
    return reverse('financeiro:simulador_antecipacao', kwargs={'contrato_id': contrato_id})


# ===========================================================================
# R-01 — Tela formulário
# ===========================================================================

@pytest.mark.django_db
class TestSimuladorGet:
    def test_get_renderiza_form(self, cli, contrato_com_parcelas):
        resp = cli.get(_url(contrato_com_parcelas.pk))
        assert resp.status_code == 200
        assert 'parcelas_disponiveis' in resp.context

    def test_get_lista_apenas_normais_nao_pagas(self, cli, contrato_com_parcelas):
        # Pagar 1 parcela antecipadamente
        parcela = contrato_com_parcelas.parcelas.filter(tipo_parcela=TipoParcela.NORMAL).first()
        parcela.pago = True
        parcela.valor_pago = parcela.valor_atual
        parcela.data_pagamento = date.today()
        parcela.save()

        resp = cli.get(_url(contrato_com_parcelas.pk))
        ids_disponiveis = list(resp.context['parcelas_disponiveis'].values_list('id', flat=True))
        assert parcela.id not in ids_disponiveis

    def test_get_nao_lista_intermediarias(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        # Criar uma parcela intermediária
        Parcela.objects.create(
            contrato=contrato_com_parcelas,
            numero_parcela=99,
            valor_original=Decimal('5000.00'),
            valor_atual=Decimal('5000.00'),
            valor_pago=Decimal('0.00'),
            data_vencimento=date.today() + timedelta(days=30),
            tipo_parcela=TipoParcela.INTERMEDIARIA,
        )
        resp = cli.get(_url(contrato_com_parcelas.pk))
        tipos = [p.tipo_parcela for p in resp.context['parcelas_disponiveis']]
        assert 'INTERMEDIARIA' not in tipos


# ===========================================================================
# R-02 — Preview sem persistir
# ===========================================================================

@pytest.mark.django_db
class TestSimuladorPreview:
    def _parcelas_ids(self, contrato, n=2):
        return list(
            contrato.parcelas.filter(pago=False, tipo_parcela=TipoParcela.NORMAL)
            .order_by('numero_parcela')[:n]
            .values_list('id', flat=True)
        )

    def test_preview_calcula_economia(self, cli, contrato_com_parcelas):
        ids = self._parcelas_ids(contrato_com_parcelas, n=2)
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview',
            'parcelas': ids,
            'desconto': '10',
        })
        assert resp.status_code == 200
        preview = resp.context['preview']
        assert preview is not None
        assert preview['qtd'] == 2
        # economia = 10% do total original
        assert abs(preview['economia'] - preview['total_original'] * Decimal('0.10')) < Decimal('0.02')

    def test_preview_sem_parcelas_selecionadas(self, cli, contrato_com_parcelas):
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview',
            'parcelas': [],
            'desconto': '10',
        })
        assert resp.status_code == 200
        preview = resp.context['preview']
        assert preview is not None
        assert preview['qtd'] == 0

    def test_preview_nao_persiste(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = self._parcelas_ids(contrato_com_parcelas, n=1)
        cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview',
            'parcelas': ids,
            'desconto': '15',
        })
        # Parcela não deve ter sido marcada como paga
        parcela = Parcela.objects.get(id=ids[0])
        assert not parcela.pago




# ===========================================================================
# R-03 — Aplicar antecipação (só com os valores da prévia mostrada)
# ===========================================================================

def _ids(contrato, n=2):
    return list(
        contrato.parcelas.filter(pago=False, tipo_parcela=TipoParcela.NORMAL)
        .order_by('numero_parcela')[:n]
        .values_list('id', flat=True)
    )


def _aplicar(cli, contrato, ids, desconto, **extra):
    """Calcula a prévia e envia o formulário final como a tela envia."""
    previa = cli.post(_url(contrato.pk), {
        'action': 'preview', 'parcelas': ids, 'desconto': desconto,
    }).context['preview']
    dados = {
        'action': 'aplicar', 'parcelas': ids, 'desconto': str(previa['desconto_perc']),
        'total_previsto': str(previa['total_antecipado']),
        'qtd_prevista': previa['qtd'],
        'data_simulacao': previa['data_simulacao'].isoformat(),
    }
    dados.update(extra)
    return previa, cli.post(_url(contrato.pk), dados)


@pytest.mark.django_db
class TestSimuladorAplicar:

    def test_aplicar_quita_parcelas_e_nao_mexe_na_nao_selecionada(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        todas = _ids(contrato_com_parcelas, n=3)
        _, resp = _aplicar(cli, contrato_com_parcelas, todas[:2], '10')
        assert resp.status_code == 302
        for pk in todas[:2]:
            assert Parcela.objects.get(id=pk).pago is True
        assert Parcela.objects.get(id=todas[2]).pago is False

    def test_aplicar_cria_historico_antecipado(self, cli, contrato_com_parcelas):
        from financeiro.models import HistoricoPagamento
        ids = _ids(contrato_com_parcelas, n=2)
        _aplicar(cli, contrato_com_parcelas, ids, '10')
        historicos = HistoricoPagamento.objects.filter(parcela_id__in=ids)
        assert historicos.count() == 2
        assert all(h.antecipado for h in historicos)

    def test_valor_gravado_bate_com_a_previa(self, cli, contrato_com_parcelas):
        from financeiro.models import HistoricoPagamento
        ids = _ids(contrato_com_parcelas, n=2)
        previa, _ = _aplicar(cli, contrato_com_parcelas, ids, '7,5')
        gravado = sum(h.valor_pago for h in HistoricoPagamento.objects.filter(parcela_id__in=ids))
        assert gravado == previa['total_antecipado']
        assert previa['total_antecipado'] == Decimal('15416.66')  # 2 × (8333,33 − 625,00)

    def test_aplicar_desconto_zero(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = _ids(contrato_com_parcelas, n=1)
        valor = Parcela.objects.get(id=ids[0]).valor_atual
        _aplicar(cli, contrato_com_parcelas, ids, '0')
        assert Parcela.objects.get(id=ids[0]).valor_pago == valor

    def test_aplicar_desconto_completo(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = _ids(contrato_com_parcelas, n=1)
        _aplicar(cli, contrato_com_parcelas, ids, '100')
        parcela = Parcela.objects.get(id=ids[0])
        assert parcela.pago is True
        assert parcela.valor_pago == Decimal('0.00')

    def test_aplicar_redireciona_com_mensagem_do_valor(self, cli, contrato_com_parcelas):
        ids = _ids(contrato_com_parcelas, n=1)
        _, resp = _aplicar(cli, contrato_com_parcelas, ids, '5')
        assert resp.status_code == 302
        assert f'/contratos/{encode_id(contrato_com_parcelas.pk)}/' in resp['Location']
        msgs = [str(m) for m in resp.wsgi_request._messages]
        assert any('Pagamento de R$ 7.916,66 registrado' in m for m in msgs), msgs
        assert any('Continuam em aberto 5 parcela(s)' in m for m in msgs), msgs

    def test_aplicar_sem_previa_nao_grava(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = _ids(contrato_com_parcelas, n=1)
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'aplicar', 'parcelas': ids, 'desconto': '10',
        })
        assert resp.status_code == 200
        assert 'Calcule a antecipação' in resp.context['aviso_divergencia']
        assert Parcela.objects.get(id=ids[0]).pago is False

    def test_total_diferente_da_previa_nao_grava(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela, HistoricoPagamento
        ids = _ids(contrato_com_parcelas, n=1)
        # Entre a prévia e a confirmação a parcela mudou de valor.
        _, resp = _aplicar(cli, contrato_com_parcelas, ids, '10', total_previsto='1.00')
        assert resp.status_code == 200
        assert 'Os valores mudaram' in resp.context['aviso_divergencia']
        assert Parcela.objects.get(id=ids[0]).pago is False
        assert not HistoricoPagamento.objects.exists()
        # A tela devolve a prévia nova, pronta para registrar.
        assert resp.context['preview']['qtd'] == 1

    def test_parcela_paga_depois_da_previa_nao_grava(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = _ids(contrato_com_parcelas, n=2)
        previa = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview', 'parcelas': ids, 'desconto': '10'}).context['preview']
        Parcela.objects.filter(id=ids[0]).update(pago=True)
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'aplicar', 'parcelas': ids, 'desconto': '10',
            'total_previsto': str(previa['total_antecipado']), 'qtd_prevista': 2,
            'data_simulacao': previa['data_simulacao'].isoformat(),
        })
        assert resp.status_code == 200
        assert 'já foi paga' in resp.context['aviso_divergencia']
        assert Parcela.objects.get(id=ids[1]).pago is False

    def test_simulacao_de_outro_dia_nao_grava(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela
        ids = _ids(contrato_com_parcelas, n=1)
        _, resp = _aplicar(cli, contrato_com_parcelas, ids, '10', data_simulacao='2000-01-01')
        assert resp.status_code == 200
        assert 'outro dia' in resp.context['aviso_divergencia']
        assert Parcela.objects.get(id=ids[0]).pago is False


# ===========================================================================
# Bug 46 / HU-09 CT-04 — desconto fora de 0–100% e centavos na tabela
# ===========================================================================

@pytest.mark.django_db
class TestDescontoInvalido:

    @pytest.mark.parametrize('desconto', ['150', '100.01', '-5', 'abc'])
    def test_desconto_fora_de_faixa_e_rejeitado_sem_gravar(self, cli, contrato_com_parcelas, desconto):
        from financeiro.models import Parcela, HistoricoPagamento
        ids = _ids(contrato_com_parcelas, n=1)
        for action in ('preview', 'aplicar'):
            resp = cli.post(_url(contrato_com_parcelas.pk), {
                'action': action, 'parcelas': ids, 'desconto': desconto,
                'total_previsto': '0.00', 'qtd_prevista': 1,
                'data_simulacao': date.today().isoformat(),
            })
            assert resp.status_code == 200
            assert resp.context['erro_desconto']
            assert resp.context['preview'] is None
            assert 'is-invalid' in resp.content.decode()
        assert Parcela.objects.get(id=ids[0]).pago is False
        assert not HistoricoPagamento.objects.exists()

    def test_desconto_invalido_no_json_responde_400(self, cli, contrato_com_parcelas):
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview', 'formato': 'json',
            'parcelas': _ids(contrato_com_parcelas, 1), 'desconto': '150'})
        assert resp.status_code == 400
        assert '100%' in resp.json()['erro']


@pytest.mark.django_db
class TestPreviaJson:

    def test_json_traz_centavos_e_nao_grava(self, cli, contrato_com_parcelas):
        from financeiro.models import Parcela, HistoricoPagamento
        ids = _ids(contrato_com_parcelas, n=3)
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview', 'formato': 'json', 'parcelas': ids, 'desconto': '10'})
        assert resp.status_code == 200
        dados = resp.json()
        assert dados['qtd'] == 3
        assert dados['total_original'] == '24999.99'  # 3 × 8.333,33: sem perder centavos
        assert dados['total_original_fmt'] == 'R$ 24.999,99'
        assert dados['itens'][0]['desconto_valor'] == '833.33'
        assert dados['total_antecipado'] == '22500.00'
        assert not Parcela.objects.filter(id__in=ids, pago=True).exists()
        assert not HistoricoPagamento.objects.exists()

    def test_json_bate_com_a_previa_da_tela(self, cli, contrato_com_parcelas):
        ids = _ids(contrato_com_parcelas, n=2)
        dados = {'action': 'preview', 'parcelas': ids, 'desconto': '12.5'}
        tela = cli.post(_url(contrato_com_parcelas.pk), dados).context['preview']
        json_ = cli.post(_url(contrato_com_parcelas.pk), {**dados, 'formato': 'json'}).json()
        assert Decimal(json_['total_antecipado']) == tela['total_antecipado']
        assert Decimal(json_['economia']) == tela['economia']


@pytest.mark.django_db
class TestTelaSimulador:

    def test_botoes_com_efeito_explicito(self, cli, contrato_com_parcelas):
        html = cli.get(_url(contrato_com_parcelas.pk)).content.decode()
        assert 'Calcular antecipação' in html
        assert 'Visualizar Prévia' not in html
        assert 'data-valor="8333,33"' not in html

    def test_previa_mostra_valor_validade_e_saldo_restante(self, cli, contrato_com_parcelas):
        ids = _ids(contrato_com_parcelas, n=2)
        resp = cli.post(_url(contrato_com_parcelas.pk), {
            'action': 'preview', 'parcelas': ids, 'desconto': '10'})
        html = resp.content.decode()
        previa = resp.context['preview']
        assert 'Registrar pagamento de R$ 15.000,00' in html
        assert previa['saldo_restante_qtd'] == 4
        assert previa['saldo_restante_valor'] == Decimal('33333.32')
        assert 'R$ 33.333,32' in html
        assert date.today().strftime('%d/%m/%Y') in html
        assert 'name="total_previsto" value="15000.00"' in html
        assert 'Descartar simulação' in html
