"""
Detalhe do contrato — entrega 2 da revisão de UX.

- abas (Visão geral, Parcelas, Boletos, Reajustes, Dados, Documentos, Relatórios)
  e cada bloco da página marcado com a(s) aba(s) a que pertence;
- barra de ações com Financeiro e Mais ações; cancelamento separado;
- próximos vencimentos e total de boletos no contexto;
- conta e convênio mascarados; parâmetros de intermediárias só quando usados.
"""
import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.hashids_utils import encode_id
from core.templatetags.format_filters import mascarar_final
from tests.fixtures.factories import ContaBancariaFactory, ContratoFactory, SuperUserFactory


@pytest.fixture
def client_logado(client, db):
    client.force_login(SuperUserFactory())
    return client


@pytest.fixture
def contrato(db):
    contrato = ContratoFactory()
    hoje = timezone.localdate()
    for i, p in enumerate(contrato.parcelas.order_by('numero_parcela')):
        p.data_vencimento = hoje + timedelta(days=30 * (i + 1))
        p.save()
    return contrato


def _html(client, contrato):
    resp = client.get(reverse('contratos:detalhe', kwargs={'hid': encode_id(contrato.pk)}))
    assert resp.status_code == 200
    return resp, resp.content.decode()


class TestMascararFinal:

    @pytest.mark.parametrize('valor, visiveis, esperado', [
        ('12345678', 3, '•••••678'),
        ('1234', 3, '•234'),
        ('123', 3, '•••'),
        ('', 3, ''),
        (None, 3, ''),
        (987654, 2, '••••54'),
        ('12345', 'x', '••345'),
    ])
    def test_mostra_so_o_final(self, valor, visiveis, esperado):
        assert mascarar_final(valor, visiveis) == esperado


@pytest.mark.django_db
class TestAbas:

    ABAS = ('geral', 'parcelas', 'boletos', 'reajustes', 'dados', 'documentos', 'relatorios')

    def test_barra_de_abas(self, client_logado, contrato):
        _, html = _html(client_logado, contrato)
        assert 'role="tablist"' in html
        for aba in self.ABAS:
            assert f'data-aba="{aba}"' in html

    def test_blocos_pertencem_a_abas_existentes(self, client_logado, contrato):
        _, html = _html(client_logado, contrato)
        marcas = re.findall(r'data-ct-aba="([^"]+)"', html)
        assert marcas, 'nenhum bloco marcado com aba'
        for marca in marcas:
            for aba in marca.split():
                assert aba in self.ABAS, marca

    def test_secoes_principais_em_suas_abas(self, client_logado, contrato):
        _, html = _html(client_logado, contrato)
        assert 'id="ct-parcelas" tabindex="-1" data-ct-aba="parcelas"' in html
        assert 'id="ct-boletos" tabindex="-1" data-ct-aba="boletos"' in html
        assert 'data-ct-aba="relatorios" class="card mt-4" id="card-relatorios"' in html
        assert 'data-ct-aba="documentos"' in html

    def test_proximos_vencimentos_e_boletos_no_contexto(self, client_logado, contrato):
        resp, html = _html(client_logado, contrato)
        proximas = resp.context['proximas_parcelas']
        assert 1 <= len(proximas) <= 3
        datas = [p.data_vencimento for p in proximas]
        assert datas == sorted(datas)
        assert resp.context['total_boletos'] == sum(1 for p in contrato.parcelas.all() if p.tem_boleto)
        assert 'Próximos vencimentos' in html


@pytest.mark.django_db
class TestBarraDeAcoes:

    def test_menus_financeiro_e_mais_acoes(self, client_logado, contrato):
        _, html = _html(client_logado, contrato)
        assert html.count('class="ct-menu"') == 2
        for item in ('Registrar pagamento', 'Gerar carnê', 'Simular antecipação', 'Renegociar',
                     'Emitir recibo', 'Quadro-resumo', 'Minutas', 'Simular cessão',
                     'Simular rescisão', 'Cancelar contrato'):
            assert item in html
        assert 'class="ct-menu-perigo" onclick="confirmarCancelamento()"' in html
        assert 'data-aba-destino="parcelas" data-filtro-parcelas="abertas"' in html

    def test_contrato_cancelado_sem_menus(self, client_logado, contrato):
        contrato.status = 'CANCELADO'
        contrato.save(update_fields=['status'])
        _, html = _html(client_logado, contrato)
        assert 'class="ct-menu"' not in html
        assert 'Editar contrato' in html


@pytest.mark.django_db
class TestDadosSensiveisEIntermediarias:

    def test_conta_e_convenio_mascarados(self, client_logado, contrato):
        conta = ContaBancariaFactory(imobiliaria=contrato.imobiliaria, conta='12345678', convenio='87654321')
        resp, html = _html(client_logado, contrato)
        assert resp.context['conta_bancaria'].pk == conta.pk
        assert '12345678' not in html
        assert '87654321' not in html
        assert '•••••678' in html
        assert '•••••321' in html

    def test_parametros_de_intermediarias_so_quando_usados(self, client_logado, contrato):
        contrato.intermediarias_reduzem_pmt = False
        contrato.intermediarias_reajustadas = False
        contrato.save(update_fields=['intermediarias_reduzem_pmt', 'intermediarias_reajustadas'])
        resp, html = _html(client_logado, contrato)
        if resp.context.get('total_intermediarias', 0) == 0:
            assert 'fa-sliders-h"></i> Parâmetros de Intermediárias' not in html
