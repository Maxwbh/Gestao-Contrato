"""
HU-21 — Portal do comprador, revisão de UX (entrega 4).

- Início: a próxima obrigação (atraso primeiro) com contrato, vencimento, valor
  e meios de pagamento válidos.
- Boletos: escolher o contrato, ver a situação do último comprovante e os meios
  de pagamento de cada parcela.
- Contrato cancelado não aparece como dívida nem oferece pagamento.
- Isolamento: um comprador nunca vê contrato, boleto ou comprovante de outro.
- Cenário: primeiro acesso, recuperação de senha e a mesma lista de contratos.
"""
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from contratos.models import StatusContrato
from core.models import AcessoUsuario
from financeiro.models import StatusBoleto
from portal_comprador.models import AcessoComprador, ComprovantePagamentoUpload
from tests.fixtures.factories import ContratoFactory, CompradorFactory, UserFactory

pytestmark = pytest.mark.django_db

LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'
PIX = '00020126580014br.gov.bcb.pix0136chave-pix-teste'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _emitir(parcela, dias, pdf=True):
    parcela.data_vencimento = timezone.localdate() + timedelta(days=dias)
    parcela.nosso_numero = f'NN{parcela.pk}'
    parcela.status_boleto = StatusBoleto.GERADO
    parcela.linha_digitavel = LINHA
    parcela.pix_copia_cola = PIX
    if pdf:
        parcela.boleto_pdf_db = b'%PDF-1.4 boleto'
    parcela.save()
    return parcela


def _logar(client, comprador):
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=comprador, usuario=UserFactory())
    client.force_login(acesso.usuario)
    return acesso


@pytest.fixture
def dois_contratos(client):
    """Comprador A com dois contratos; comprador B com um contrato."""
    a = CompradorFactory()
    c1 = ContratoFactory(comprador=a, numero_contrato='CTR-A1')
    c2 = ContratoFactory(comprador=a, numero_contrato='CTR-A2')
    b = CompradorFactory()
    cb = ContratoFactory(comprador=b, numero_contrato='CTR-B1')
    _logar(client, a)
    return {'a': a, 'b': b, 'c1': c1, 'c2': c2, 'cb': cb}


def _primeira(contrato):
    return contrato.parcelas.order_by('numero_parcela').first()


class TestProximaObrigacao:
    def test_sem_atraso_destaca_a_proxima_com_meios_de_pagamento(self, client, dois_contratos):
        p = _emitir(_primeira(dois_contratos['c2']), dias=3)
        resp = client.get('/portal/')
        assert resp.status_code == 200
        assert resp.context['proxima_obrigacao'].pk == p.pk
        html = resp.content.decode()
        bloco = html[html.index('Próximo pagamento'):html.index('class="stat-row"')]
        assert 'Contrato CTR-A2' in bloco
        assert p.data_vencimento.strftime('%d/%m/%Y') in bloco
        assert 'Copiar código Pix' in bloco
        assert 'Copiar linha digitável' in bloco
        assert reverse('portal_comprador:download_boleto', args=[p.pk]) in bloco

    def test_atraso_tem_prioridade(self, client, dois_contratos):
        _emitir(_primeira(dois_contratos['c1']), dias=2)
        atrasada = _emitir(_primeira(dois_contratos['c2']), dias=-10)
        resp = client.get('/portal/')
        assert resp.context['proxima_obrigacao'].pk == atrasada.pk
        html = resp.content.decode()
        assert html.index('Pagamento em atraso') < html.index('class="stat-row"')
        # Em atraso vem antes de próximas
        assert html.index('<!-- Em atraso -->') < html.index('<!-- Próximas a vencer -->')
        # vencido: 2ª via com valor de hoje (encargos), não o boleto original
        assert 'Gerar 2ª via atualizada (PDF)' in html
        valores = atrasada.calcular_valores_hoje()
        assert valores['valor_total_hoje'] > atrasada.valor_atual
        bloco = html[html.index('Pagamento em atraso'):html.index('class="stat-row"')]
        assert 'Copiar linha digitável' not in bloco

    def test_contrato_cancelado_nao_aparece_como_divida(self, client, dois_contratos):
        c2 = dois_contratos['c2']
        _emitir(_primeira(c2), dias=-10)
        c2.status = StatusContrato.CANCELADO
        c2.save(update_fields=['status'])
        resp = client.get('/portal/')
        assert resp.context['stats_parcelas']['vencidas'] == 0
        assert not resp.context['parcelas_atrasadas']
        assert 'Pagamento em atraso' not in resp.content.decode()
        po = resp.context['proxima_obrigacao']
        assert po is None or po.contrato_id != c2.pk

    def test_segunda_via_de_contrato_cancelado_e_recusada(self, client, dois_contratos):
        c2 = dois_contratos['c2']
        p = _emitir(_primeira(c2), dias=-10)
        c2.status = StatusContrato.CANCELADO
        c2.save(update_fields=['status'])
        resp = client.post(reverse('portal_comprador:api_portal_segunda_via', args=[p.pk]))
        assert resp.status_code == 400
        assert 'encerrado' in resp.json()['erro']


class TestBoletosPorContrato:
    def test_filtro_por_contrato_e_estatisticas_do_recorte(self, client, dois_contratos):
        c1, c2 = dois_contratos['c1'], dois_contratos['c2']
        resp = client.get(f'/portal/boletos/?contrato={c2.pk}')
        assert resp.status_code == 200
        contratos_listados = {p.contrato_id for p in resp.context['parcelas']}
        assert contratos_listados == {c2.pk}
        assert resp.context['stats']['total'] == c2.parcelas.count()
        html = resp.content.decode()
        assert 'Todos os contratos' in html
        # filtros de situação mantêm o contrato escolhido
        assert f'?status=vencidos&contrato={c2.pk}' in html
        assert f'?status=a_pagar&contrato={c2.pk}' in html
        assert 'Contrato CTR-A1' not in html.split('Mostrando apenas')[1]
        assert c1.pk not in contratos_listados

    def test_contrato_invalido_ou_de_outro_comprador_e_ignorado(self, client, dois_contratos):
        cb = dois_contratos['cb']
        for valor in ('abc', str(cb.pk), '999999'):
            resp = client.get(f'/portal/boletos/?contrato={valor}')
            assert resp.status_code == 200
            assert resp.context['contrato_id'] is None
            assert cb.pk not in {p.contrato_id for p in resp.context['parcelas']}
            assert 'CTR-B1' not in resp.content.decode()

    def test_formas_de_pagamento_na_lista(self, client, dois_contratos):
        p = _emitir(_primeira(dois_contratos['c1']), dias=5)
        resp = client.get(f'/portal/boletos/?status=a_pagar&contrato={dois_contratos["c1"].pk}')
        html = resp.content.decode()
        assert 'Ver formas de pagamento' in html
        assert f'id="linha-{p.pk}"' in html
        assert f'id="pix-{p.pk}"' in html

    def test_parcela_sem_boleto_explica_e_nao_oferece_pagamento(self, client, dois_contratos):
        p = _primeira(dois_contratos['c1'])
        resp = client.get(f'/portal/boletos/?contrato={dois_contratos["c1"].pk}&status=a_pagar')
        html = resp.content.decode()
        assert 'O boleto desta parcela ainda não foi emitido' in html
        assert f'id="linha-{p.pk}"' not in html


class TestSituacaoDoComprovante:
    def _comprovante(self, parcela, status, motivo=''):
        return ComprovantePagamentoUpload.objects.create(
            parcela=parcela,
            comprovante=SimpleUploadedFile('c.pdf', b'%PDF-1.4 x', content_type='application/pdf'),
            valor_informado=Decimal('100.00'),
            data_pagamento_informada=timezone.localdate(),
            status=status,
            motivo_rejeicao=motivo,
        )

    def test_em_analise_aparece_na_lista(self, client, dois_contratos):
        p = _primeira(dois_contratos['c2'])
        self._comprovante(p, ComprovantePagamentoUpload.STATUS_PENDENTE)
        resp = client.get(f'/portal/boletos/?contrato={dois_contratos["c2"].pk}&status=a_pagar')
        html = resp.content.decode()
        assert 'Comprovante em análise' in html
        assert 'Enviar outro comprovante' in html

    def test_recusado_mostra_o_motivo_do_ultimo(self, client, dois_contratos):
        p = _primeira(dois_contratos['c2'])
        self._comprovante(p, ComprovantePagamentoUpload.STATUS_PENDENTE)
        ComprovantePagamentoUpload.objects.filter(parcela=p).update(
            criado_em=timezone.now() - timedelta(days=2))
        self._comprovante(p, ComprovantePagamentoUpload.STATUS_REJEITADO, 'Valor diferente da parcela')
        resp = client.get(f'/portal/boletos/?contrato={dois_contratos["c2"].pk}&status=a_pagar')
        html = resp.content.decode()
        assert 'Comprovante recusado' in html
        assert 'Valor diferente da parcela' in html
        assert 'Enviar novo comprovante' in html


class TestPdfNoPortal:
    def test_pdf_guardado_no_banco_e_servido(self, client, dois_contratos):
        p = _emitir(_primeira(dois_contratos['c1']), dias=5)
        resp = client.get(reverse('portal_comprador:download_boleto', args=[p.pk]))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'application/pdf'
        assert resp.content == b'%PDF-1.4 boleto'
        resp = client.get(reverse('portal_comprador:visualizar_boleto', args=[p.pk]))
        assert resp.status_code == 200

    def test_boleto_cancelado_nao_e_servido(self, client, dois_contratos):
        p = _emitir(_primeira(dois_contratos['c1']), dias=5)
        p.status_boleto = StatusBoleto.CANCELADO
        p.save()
        resp = client.get(reverse('portal_comprador:download_boleto', args=[p.pk]))
        assert resp.status_code == 302
        assert resp['Content-Type'] != 'application/pdf'
        resp = client.get(reverse('portal_comprador:visualizar_boleto', args=[p.pk]))
        assert resp.status_code == 410


class TestIsolamentoEntreCompradores:
    """Comprador A nunca vê contrato, boleto ou comprovante do comprador B."""

    def test_rotas_com_id_de_outro_comprador(self, client, dois_contratos):
        cb = dois_contratos['cb']
        pb = _emitir(_primeira(cb), dias=-5)
        rotas_get = [
            reverse('portal_comprador:detalhe_contrato', args=[cb.pk]),
            reverse('portal_comprador:download_boleto', args=[pb.pk]),
            reverse('portal_comprador:visualizar_boleto', args=[pb.pk]),
            reverse('portal_comprador:upload_comprovante', args=[pb.pk]),
            reverse('portal_comprador:api_parcelas_contrato', args=[cb.pk]),
            reverse('portal_comprador:api_portal_linha_digitavel', args=[pb.pk]),
            reverse('portal_comprador:portal_timeline', args=[cb.pk]),
            reverse('portal_comprador:simulador_antecipacao', args=[cb.pk]),
        ]
        for url in rotas_get:
            resp = client.get(url)
            assert resp.status_code in (302, 403, 404), url
            assert resp.get('Content-Type') != 'application/pdf', url
            assert LINHA not in resp.content.decode(errors='ignore'), url
        # A 2ª via é gerada só por POST (item 7): de outro comprador não gera.
        resp = client.post(reverse('portal_comprador:download_segunda_via', args=[pb.pk]))
        assert resp.status_code in (302, 403, 404)
        assert resp.get('Content-Type') != 'application/pdf'
        resp = client.post(reverse('portal_comprador:api_portal_segunda_via', args=[pb.pk]))
        assert resp.status_code == 404

    def test_listas_nao_mostram_dados_de_outro_comprador(self, client, dois_contratos):
        cb = dois_contratos['cb']
        pb = _emitir(_primeira(cb), dias=-5)
        ComprovantePagamentoUpload.objects.create(
            parcela=pb,
            comprovante=SimpleUploadedFile('b.pdf', b'%PDF-1.4 b', content_type='application/pdf'),
            valor_informado=Decimal('1.00'),
            data_pagamento_informada=timezone.localdate(),
            motivo_rejeicao='MOTIVO-DO-B',
            status=ComprovantePagamentoUpload.STATUS_REJEITADO,
        )
        for url in ('/portal/', '/portal/contratos/', '/portal/boletos/',
                    '/portal/boletos/?status=vencidos', '/portal/historico/',
                    '/portal/api/resumo-financeiro/', '/portal/api/vencimentos/',
                    '/portal/api/boletos/'):
            resp = client.get(url)
            assert resp.status_code == 200, url
            html = resp.content.decode()
            assert 'CTR-B1' not in html, url
            assert 'MOTIVO-DO-B' not in html, url
            assert LINHA not in html, url


class TestPrimeiroAcessoERecuperacao:
    """Cenário HU-21: primeiro acesso, recuperar a conta e ver os mesmos contratos."""

    def _contratos_listados(self, client):
        resp = client.get('/portal/contratos/')
        assert resp.status_code == 200
        return sorted(c.numero_contrato for c in resp.context['contratos'])

    def test_mesma_lista_sem_novo_cadastro_nem_vinculo_interno(self, client):
        from core.validators import gerar_cpf_valido
        comprador = CompradorFactory(cpf=gerar_cpf_valido(), email='primeiro.acesso@exemplo.com')
        ContratoFactory(comprador=comprador, numero_contrato='CTR-P1')
        ContratoFactory(comprador=comprador, numero_contrato='CTR-P2')
        ContratoFactory(numero_contrato='CTR-OUTRO')
        documento = re.sub(r'\D', '', comprador.cpf)

        # 1) Primeiro acesso: não entra logado; confirma pelo link do e-mail do cadastro
        resp = client.post('/portal/cadastro/', {
            'documento': documento, 'email': comprador.email,
            'senha': 'SenhaForte@123', 'confirmar_senha': 'SenhaForte@123',
        })
        assert resp.status_code == 302 and resp.url == '/portal/login/'
        assert '_auth_user_id' not in client.session
        assert len(mail.outbox) == 1 and mail.outbox[0].to == [comprador.email]
        confirmar = re.search(r'/portal/verificar-email/[^/\s]+/', mail.outbox[0].body).group(0)
        resp = client.post(confirmar, {'senha': 'SenhaForte@123'})
        assert resp.status_code == 302 and resp.url == '/portal/'
        antes = self._contratos_listados(client)
        assert antes == ['CTR-P1', 'CTR-P2']
        client.post('/portal/logout/')

        # 2) Recuperação de senha pelo link enviado por e-mail
        mail.outbox.clear()
        resp = client.post('/portal/esqueci-senha/', {'documento': documento})
        assert resp.status_code == 302
        assert len(mail.outbox) == 1
        link = re.search(r'/portal/redefinir-senha/[^/\s]+/[^/\s]+/', mail.outbox[0].body).group(0)
        resp = client.post(link, {'nova_senha': 'NovaSenha@789', 'confirmar_senha': 'NovaSenha@789'})
        assert resp.status_code == 302

        # 3) Login com a nova senha: a mesma lista de contratos próprios
        resp = client.post('/portal/login/', {'documento': documento, 'senha': 'NovaSenha@789'})
        assert resp.status_code == 302
        assert self._contratos_listados(client) == antes

        # Sem novo cadastro nem vínculo com a equipe interna
        acessos = AcessoComprador.objects.filter(comprador=comprador)
        assert acessos.count() == 1
        usuario = acessos.get().usuario
        assert not AcessoUsuario.objects.filter(usuario=usuario).exists()
        assert not usuario.is_staff and not usuario.is_superuser
        # o link de recuperação não vale de novo depois da troca
        resp = client.get(link)
        assert resp.status_code == 302 and 'esqueci-senha' in resp.url
