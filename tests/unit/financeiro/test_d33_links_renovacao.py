"""
D33 (revisão 2) — 2ª via simples, link expirado, relatório pré-implantação e
botão "Compartilhar".

| Situação                                  | Regra                                                   |
|-------------------------------------------|---------------------------------------------------------|
| 2ª via simples com link válido            | mantém o link                                           |
| 2ª via simples com link expirado          | novo link só mediante solicitação autenticada           |
|   - equipe                                | acesso à imobiliária (senão 404) e permissão de edição  |
|   - comprador no portal                   | só nas suas parcelas                                    |
|   - parcela paga/cancelada, contrato canc.| não ganha link novo                                     |
|   - auditoria                             | registra quem pediu                                     |
| Reemissão                                 | novo link, anterior inválido (test_d33_prazo_link_...)  |
| Relatório pré-implantação                 | por imobiliária, sem alterar dados                      |
| Botão "Compartilhar" com link vencido     | oferece "Gerar novo link" em vez do link inválido       |
"""
import csv
import io
from datetime import date, datetime, time, timedelta
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from contratos.models import StatusContrato
from core.hashids_utils import encode_id
from core.models import LogAuditoria
from financeiro.models import Parcela, StatusBoleto
from financeiro.services.boleto_publico import link_publico_valido
from portal_comprador.models import AcessoComprador
from tests.fixtures.factories import (
    AcessoUsuarioFactory,
    ContaBancariaFactory,
    ContratoFactory,
    ImobiliariaFactory,
    SuperUserFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

PDF = b'%PDF-1.4 boleto'
LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'


@pytest.fixture(autouse=True)
def _limpa_cache():
    from django.core.cache import cache
    cache.clear()
    yield
    cache.clear()


def _fim_do_dia(d):
    return timezone.make_aware(datetime.combine(d, time(23, 59, 59)))


def _emitida(parcela, venc, gerada_dias_atras=0, expira=None):
    parcela.data_vencimento = venc
    parcela.nosso_numero = f'{parcela.pk:05d}'
    parcela.status_boleto = StatusBoleto.GERADO
    parcela.linha_digitavel = LINHA
    parcela.boleto_pdf_db = PDF
    parcela.data_geracao_boleto = timezone.now() - timedelta(days=gerada_dias_atras)
    parcela.token_expira_em = expira
    parcela.save()
    return parcela


def _vencida(parcela):
    """Link fora do prazo: vencimento há 200 dias, gerado há 230."""
    venc = timezone.localdate() - timedelta(days=200)
    return _emitida(parcela, venc, gerada_dias_atras=230,
                    expira=_fim_do_dia(venc + timedelta(days=90)))


def _valida(parcela):
    return _emitida(parcela, timezone.localdate() + timedelta(days=10), gerada_dias_atras=1)


@pytest.fixture
def contrato():
    c = ContratoFactory()
    ContaBancariaFactory(imobiliaria=c.imobiliaria, provider='pycobranca')
    return c


def _parcela(contrato, n=0):
    return contrato.parcelas.order_by('numero_parcela')[n]


def _url_equipe(p):
    return reverse('financeiro:gerar_novo_link_publico', args=[encode_id(p.pk)])


def _url_portal(p):
    return reverse('portal_comprador:api_portal_link_publico', args=[p.pk])


@pytest.fixture
def portal(client, contrato):
    usuario = UserFactory()
    AcessoComprador.objects.create(email_verificado=True, comprador=contrato.comprador, usuario=usuario, ativo=True)
    client.force_login(usuario)
    return client


# ---------------------------------------------------------------------------
# 1. 2ª via simples com link válido mantém o link
# ---------------------------------------------------------------------------

class TestSegundaViaSimples:
    def _resultado(self):
        return {'sucesso': True, 'pdf_content': PDF, 'valor_total': 1,
                'valor_juros': 0, 'valor_multa': 0, 'linha_digitavel': LINHA}

    @pytest.mark.parametrize('estado', ['valido', 'vencido'])
    def test_segunda_via_da_equipe_nao_mexe_no_link(self, client, contrato, estado):
        p = (_valida if estado == 'valido' else _vencida)(_parcela(contrato))
        token, expira = p.token_publico, p.token_expira_em
        client.force_login(SuperUserFactory())
        with patch('financeiro.services.boleto_service.BoletoService.gerar_segunda_via',
                   return_value=self._resultado()):
            r = client.get(reverse('financeiro:segunda_via_boleto', args=[encode_id(p.pk)])
                           + '?download=1')
        assert r.status_code == 200
        p.refresh_from_db()
        assert (p.token_publico, p.token_expira_em) == (token, expira)
        # Link vencido não é renovado sozinho: só por solicitação explícita.
        assert link_publico_valido(p) is (estado == 'valido')

    def test_segunda_via_do_portal_nao_mexe_no_link(self, portal, contrato):
        p = _valida(_parcela(contrato))
        token, expira = p.token_publico, p.token_expira_em
        with patch('financeiro.services.boleto_service.BoletoService.gerar_segunda_via',
                   return_value=self._resultado()):
            r = portal.post(reverse('portal_comprador:download_segunda_via', args=[p.pk]))
        assert r.status_code == 200
        p.refresh_from_db()
        assert (p.token_publico, p.token_expira_em) == (token, expira)

    def test_pedir_link_valido_devolve_o_mesmo(self, client, contrato):
        p = _valida(_parcela(contrato))
        token, expira = p.token_publico, p.token_expira_em
        client.force_login(SuperUserFactory())
        r = client.post(_url_equipe(p))
        assert r.status_code == 200
        data = r.json()
        assert data['sucesso'] and data['renovado'] is False
        assert data['link'].endswith(p.get_link_publico())
        p.refresh_from_db()
        assert (p.token_publico, p.token_expira_em) == (token, expira)
        assert not LogAuditoria.objects.filter(acao='LINK_PUBLICO_RENOVADO').exists()


# ---------------------------------------------------------------------------
# 2. Link expirado: novo link mediante solicitação autenticada
# ---------------------------------------------------------------------------

class TestNovoLinkEquipe:
    def test_gera_novo_link_com_o_prazo_da_regra(self, client, contrato):
        p = _vencida(_parcela(contrato))
        antigo = p.get_link_publico()
        assert client.get(antigo).status_code == 404

        usuario = SuperUserFactory()
        client.force_login(usuario)
        r = client.post(_url_equipe(p))
        assert r.status_code == 200, r.content
        data = r.json()
        assert data['sucesso'] and data['renovado'] is True

        p.refresh_from_db()
        novo = p.get_link_publico()
        assert novo != antigo
        assert data['link'].endswith(novo)
        # Prazo: max(agora + 90, vencimento + 90) = agora + 90 (vencimento antigo).
        assert p.token_expira_em == _fim_do_dia(timezone.localdate() + timedelta(days=90))
        assert data['valido_ate'] == (timezone.localdate() + timedelta(days=90)).strftime('%d/%m/%Y')

        client.logout()
        assert client.get(novo).status_code == 200
        assert client.get(antigo).status_code == 404

        log = LogAuditoria.objects.get(acao='LINK_PUBLICO_RENOVADO', entidade_pk=p.pk)
        assert log.usuario == usuario
        assert log.entidade == 'Parcela'
        assert log.dados['origem'] == 'equipe'
        assert log.dados['imobiliaria_id'] == contrato.imobiliaria_id
        assert str(p.token_publico) not in str(log.dados) + log.descricao

    def test_usuario_da_imobiliaria_com_permissao(self, client, contrato):
        p = _vencida(_parcela(contrato))
        acesso = AcessoUsuarioFactory(imobiliaria=contrato.imobiliaria,
                                      contabilidade=contrato.imobiliaria.contabilidade,
                                      pode_editar=True)
        client.force_login(acesso.usuario)
        r = client.post(_url_equipe(p))
        assert r.status_code == 200 and r.json()['renovado'] is True

    def test_outra_imobiliaria_nao_gera(self, client, contrato, rf):
        from django.http import Http404
        from financeiro.views import gerar_novo_link_publico
        p = _vencida(_parcela(contrato))
        token = p.token_publico
        outra = ImobiliariaFactory()
        acesso = AcessoUsuarioFactory(imobiliaria=outra, contabilidade=outra.contabilidade,
                                      pode_editar=True)
        client.force_login(acesso.usuario)
        # O middleware de isolamento barra antes (403)...
        assert client.post(_url_equipe(p)).status_code == 403
        # ...e a própria view também responde 404 (defesa em profundidade).
        req = rf.post(_url_equipe(p))
        req.user = acesso.usuario
        with pytest.raises(Http404):
            gerar_novo_link_publico(req, encode_id(p.pk))
        p.refresh_from_db()
        assert p.token_publico == token
        assert not LogAuditoria.objects.filter(acao='LINK_PUBLICO_RENOVADO').exists()

    def test_somente_leitura_recebe_403(self, client, contrato):
        p = _vencida(_parcela(contrato))
        token = p.token_publico
        acesso = AcessoUsuarioFactory(imobiliaria=contrato.imobiliaria,
                                      contabilidade=contrato.imobiliaria.contabilidade,
                                      pode_editar=False)
        client.force_login(acesso.usuario)
        assert client.post(_url_equipe(p)).status_code == 403
        p.refresh_from_db()
        assert p.token_publico == token

    def test_sem_login_e_get_nao_geram(self, client, contrato):
        p = _vencida(_parcela(contrato))
        token = p.token_publico
        r = client.post(_url_equipe(p))
        assert r.status_code == 302
        client.force_login(SuperUserFactory())
        assert client.get(_url_equipe(p)).status_code == 405
        p.refresh_from_db()
        assert p.token_publico == token

    @pytest.mark.parametrize('estado', ['pago', 'boleto_cancelado', 'contrato_cancelado',
                                        'nao_emitido'])
    def test_sem_link_novo(self, client, contrato, estado):
        p = _vencida(_parcela(contrato))
        if estado == 'pago':
            Parcela.objects.filter(pk=p.pk).update(pago=True, status_boleto=StatusBoleto.PAGO)
        elif estado == 'boleto_cancelado':
            Parcela.objects.filter(pk=p.pk).update(status_boleto=StatusBoleto.CANCELADO)
        elif estado == 'contrato_cancelado':
            type(contrato).objects.filter(pk=contrato.pk).update(status=StatusContrato.CANCELADO)
        else:
            Parcela.objects.filter(pk=p.pk).update(status_boleto=StatusBoleto.NAO_GERADO,
                                                   nosso_numero='')
        token = p.token_publico
        client.force_login(SuperUserFactory())
        r = client.post(_url_equipe(p))
        assert r.status_code == 400
        assert r.json()['sucesso'] is False
        p.refresh_from_db()
        assert p.token_publico == token
        assert not LogAuditoria.objects.filter(acao='LINK_PUBLICO_RENOVADO').exists()


class TestNovoLinkPortal:
    def test_comprador_gera_novo_link_da_sua_parcela(self, portal, contrato):
        p = _vencida(_parcela(contrato))
        antigo = p.get_link_publico()
        r = portal.post(_url_portal(p))
        assert r.status_code == 200, r.content
        data = r.json()
        assert data['sucesso'] and data['renovado'] is True
        p.refresh_from_db()
        assert p.get_link_publico() != antigo
        assert data['link'].endswith(p.get_link_publico())
        log = LogAuditoria.objects.get(acao='LINK_PUBLICO_RENOVADO', entidade_pk=p.pk)
        assert log.dados['origem'] == 'portal'
        assert log.usuario.acesso_comprador.comprador == contrato.comprador
        portal.logout()
        assert portal.get(antigo).status_code == 404
        assert portal.get(p.get_link_publico()).status_code == 200

    def test_link_valido_e_mantido(self, portal, contrato):
        p = _valida(_parcela(contrato))
        token = p.token_publico
        data = portal.post(_url_portal(p)).json()
        assert data['renovado'] is False
        p.refresh_from_db()
        assert p.token_publico == token

    def test_parcela_de_outro_comprador_recebe_404(self, portal, contrato):
        outro = ContratoFactory()
        p = _vencida(_parcela(outro))
        token = p.token_publico
        assert portal.post(_url_portal(p)).status_code == 404
        p.refresh_from_db()
        assert p.token_publico == token

    def test_parcela_paga_nao_ganha_link(self, portal, contrato):
        p = _vencida(_parcela(contrato))
        Parcela.objects.filter(pk=p.pk).update(pago=True)
        assert portal.post(_url_portal(p)).status_code == 400

    def test_contrato_cancelado_nao_ganha_link(self, portal, contrato):
        p = _vencida(_parcela(contrato))
        type(contrato).objects.filter(pk=contrato.pk).update(status=StatusContrato.CANCELADO)
        assert portal.post(_url_portal(p)).status_code == 400

    def test_usuario_da_equipe_nao_usa_a_api_do_portal(self, client, contrato):
        p = _vencida(_parcela(contrato))
        client.force_login(UserFactory())
        assert client.post(_url_portal(p)).status_code == 403

    def test_botao_no_portal(self, portal, contrato):
        _valida(_parcela(contrato))
        html = portal.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert 'data-link-publico=' in html
        assert 'Copiar link de pagamento' in html


# ---------------------------------------------------------------------------
# 3. Reemissão: novo link e o anterior invalidado
# ---------------------------------------------------------------------------

def test_reemissao_continua_trocando_o_link(contrato):
    from financeiro.services.boleto_publico import aplicar_prazo_link
    p = _valida(_parcela(contrato))
    token = p.token_publico
    aplicar_prazo_link(p, substituicao=True)
    assert p.token_publico != token


# ---------------------------------------------------------------------------
# 4. Relatório pré-implantação
# ---------------------------------------------------------------------------

class TestRelatorio:
    @pytest.fixture
    def cenario(self):
        a = ContratoFactory()
        b = ContratoFactory()
        hoje = timezone.localdate()
        pa = list(a.parcelas.order_by('numero_parcela')[:6])
        # Imobiliária A: 1 válido, 1 prazo vencido (legado sem prazo), 1 paga,
        # 1 boleto cancelado, 1 já expirado pela regra antiga (não conta), 1 sem boleto.
        _valida(pa[0])
        _emitida(pa[1], hoje - timedelta(days=150), gerada_dias_atras=200, expira=None)
        _valida(pa[2])
        Parcela.objects.filter(pk=pa[2].pk).update(pago=True, status_boleto=StatusBoleto.PAGO)
        _valida(pa[3])
        Parcela.objects.filter(pk=pa[3].pk).update(status_boleto=StatusBoleto.CANCELADO)
        _emitida(pa[4], hoje - timedelta(days=300), gerada_dias_atras=300,
                 expira=timezone.now() - timedelta(days=5))
        # Imobiliária B: contrato cancelado com 2 links ativos.
        for p in b.parcelas.order_by('numero_parcela')[:2]:
            _valida(p)
        type(b).objects.filter(pk=b.pk).update(status=StatusContrato.CANCELADO)
        return a, b

    def _snapshot(self):
        return list(Parcela.objects.order_by('pk').values_list(
            'pk', 'token_publico', 'token_expira_em', 'pago', 'status_boleto'))

    def test_csv_por_imobiliaria_com_total(self, cenario):
        a, b = cenario
        antes = self._snapshot()
        out = io.StringIO()
        call_command('relatorio_links_publicos', '--csv', stdout=out)
        assert self._snapshot() == antes  # não altera dados

        linhas = {r['imobiliaria']: r for r in csv.DictReader(io.StringIO(out.getvalue()))}
        la = linhas[a.imobiliaria.nome]
        assert la['imobiliaria_id'] == str(a.imobiliaria_id)
        assert (la['ativos'], la['prazo_vencido'], la['paga'], la['cancelada'],
                la['contrato_cancelado'], la['deixam_de_valer'], la['continuam_validos']) == \
               ('4', '1', '1', '1', '0', '3', '1')
        lb = linhas[b.imobiliaria.nome]
        assert (lb['ativos'], lb['contrato_cancelado'], lb['deixam_de_valer']) == ('2', '2', '2')
        total = linhas['TOTAL']
        assert (total['ativos'], total['deixam_de_valer'], total['continuam_validos']) == \
               ('6', '5', '1')

    def test_filtro_texto_e_data_de_referencia(self, cenario):
        a, _b = cenario
        out = io.StringIO()
        call_command('relatorio_links_publicos', '--imobiliaria', str(a.imobiliaria_id),
                     stdout=out)
        texto = out.getvalue()
        assert a.imobiliaria.nome in texto
        assert 'TOTAL: 4 ativo(s); deixam de valer 3' in texto

        # Daqui a um ano o link hoje válido também terá vencido pela regra.
        out = io.StringIO()
        em = (timezone.localdate() + timedelta(days=365)).isoformat()
        call_command('relatorio_links_publicos', '--imobiliaria', str(a.imobiliaria_id),
                     '--em', em, '--csv', stdout=out)
        total = list(csv.DictReader(io.StringIO(out.getvalue())))[-1]
        assert total['continuam_validos'] == '0'

    def test_data_invalida(self):
        from django.core.management.base import CommandError
        with pytest.raises(CommandError):
            call_command('relatorio_links_publicos', '--em', '05/01/2027', stdout=io.StringIO())


# ---------------------------------------------------------------------------
# 5. Botão "Compartilhar" com link vencido
# ---------------------------------------------------------------------------

class TestCompartilhar:
    def test_visualizar_boleto_link_vencido_mostra_gerar_novo(self, client, contrato):
        p = _vencida(_parcela(contrato))
        client.force_login(SuperUserFactory())
        html = client.get(reverse('financeiro:visualizar_boleto', args=[encode_id(p.pk)])).content.decode()
        assert 'Gerar novo link' in html
        assert _url_equipe(p) in html
        assert str(p.token_publico) not in html

    def test_visualizar_boleto_link_valido_compartilha(self, client, contrato):
        p = _valida(_parcela(contrato))
        client.force_login(SuperUserFactory())
        html = client.get(reverse('financeiro:visualizar_boleto', args=[encode_id(p.pk)])).content.decode()
        assert f"compartilharLink('http://testserver{p.get_link_publico()}')" in html
        assert 'id="btnNovoLink"' not in html

    def test_detalhe_do_contrato(self, client, contrato):
        vencida = _vencida(_parcela(contrato, 0))
        valida = _valida(_parcela(contrato, 1))
        client.force_login(SuperUserFactory())
        html = client.get(reverse('contratos:detalhe', args=[encode_id(contrato.pk)])).content.decode()
        assert str(vencida.token_publico) not in html
        assert f"'{valida.token_publico}', false)" in html
        assert "'', true)" in html
        assert 'Gerar novo link' in html

    def test_mensagem_de_whatsapp_sms_nao_leva_link_vencido(self, contrato):
        from financeiro.views import _link_publico_boleto
        assert _link_publico_boleto(_vencida(_parcela(contrato, 0))) == ''
        valida = _valida(_parcela(contrato, 1))
        assert _link_publico_boleto(valida).endswith(valida.get_link_publico())
