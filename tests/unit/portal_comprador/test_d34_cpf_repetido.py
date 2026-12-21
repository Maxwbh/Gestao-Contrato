"""
D34 (bug 35) — CPF repetido entre imobiliárias.

- A conta do portal fica presa ao cadastro com que foi criada.
- Outro cadastro com o mesmo CPF (outra imobiliária) só entra no portal depois
  de verificado: código ao contato do cadastro da outra imobiliária ou
  confirmação da própria imobiliária. A coincidência de CPF não libera nada.
- Portal: "Meus contratos" com imobiliária/contrato/imóvel/situação, filtro por
  imobiliária e a imobiliária em boletos e comprovantes.
- Gestão: a Alfa jamais vê contratos/cadastros da Beta por esse agrupamento.
- Os cadastros administrativos não são alterados.
"""
import re
from datetime import timedelta

import pytest
from django.core import mail, signing
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import AcessoUsuario, PerfilUsuario
from financeiro.models import StatusBoleto
from portal_comprador import vinculos as svc
from portal_comprador.models import (
    AcessoComprador, ComprovantePagamentoUpload, VinculoCadastroPortal as V,
)
from portal_comprador.views_vinculos import _SALT_CANDIDATO
from tests.fixtures.factories import (
    ContaBancariaFactory, CompradorFactory, ContratoFactory, HistoricoPagamentoFactory,
    ImobiliariaFactory, UserFactory,
)

pytestmark = pytest.mark.django_db

CPF = '111.222.333-44'
LINHA = '34191.79001 01043.510047 91020.150008 1 96610000102500'


@pytest.fixture(autouse=True)
def _limpa_cache():
    cache.clear()
    yield
    cache.clear()


def _emitir(parcela):
    parcela.data_vencimento = timezone.localdate() + timedelta(days=5)
    parcela.nosso_numero = f'NN{parcela.pk}'
    parcela.status_boleto = StatusBoleto.GERADO
    parcela.linha_digitavel = LINHA
    parcela.boleto_pdf_db = b'%PDF-1.4 boleto'
    parcela.save()
    return parcela


@pytest.fixture
def cenario(client):
    """Alfa e Beta com um cadastro cada para o mesmo CPF; conta criada na Alfa."""
    alfa = ImobiliariaFactory(nome='Imobiliaria Alfa')
    beta = ImobiliariaFactory(nome='Imobiliaria Beta', contabilidade=alfa.contabilidade)
    a = CompradorFactory(cpf=CPF, nome='Joao Alfa', email='joao.alfa@exemplo.com',
                         celular='(31) 98888-1111')
    b = CompradorFactory(cpf=CPF, nome='Joao Beta', email='joao.beta@exemplo.com',
                         celular='(31) 97777-2222')
    ca = ContratoFactory(comprador=a, imovel__imobiliaria=alfa, numero_contrato='CTR-ALFA')
    cb = ContratoFactory(comprador=b, imovel__imobiliaria=beta, numero_contrato='CTR-BETA')
    acesso = AcessoComprador.objects.create(email_verificado=True, comprador=a, usuario=UserFactory())
    client.force_login(acesso.usuario)
    pa = _emitir(ca.parcelas.order_by('numero_parcela').first())
    pb = _emitir(cb.parcelas.order_by('numero_parcela').first())
    ContaBancariaFactory(imobiliaria=beta)
    return dict(alfa=alfa, beta=beta, a=a, b=b, ca=ca, cb=cb, acesso=acesso, pa=pa, pb=pb)


def _vinculo(c, status, **kw):
    return V.objects.create(acesso=c['acesso'], comprador=c['b'], status=status, **kw)


def _verificar(c):
    # Aprovação pela imobiliária libera só os contratos da imobiliária de
    # quem aprovou (revisão D34, item 13c): aqui, a Beta.
    v = _vinculo(c, V.STATUS_VERIFICADO, metodo=V.METODO_IMOBILIARIA,
                 verificado_em=timezone.now())
    v.imobiliarias_aprovadas.add(c['beta'])
    return v


def _token(acesso, comprador_id):
    return signing.dumps({'a': acesso.pk, 'c': comprador_id}, salt=_SALT_CANDIDATO)


def _gestor(imobiliaria, admin=True):
    user = UserFactory()
    AcessoUsuario.objects.create(usuario=user, contabilidade=imobiliaria.contabilidade,
                                 imobiliaria=imobiliaria)
    if admin:
        user.perfil.papel = PerfilUsuario.PAPEL_ADMIN
        user.perfil.save()
    return user


# =============================================================================
# Bug 35 e escopo do portal
# =============================================================================

class TestEscopoDoPortal:
    def test_sem_vinculo_mostra_so_o_cadastro_da_conta(self, client, cenario):
        resp = client.get(reverse('portal_comprador:meus_contratos'))
        assert [c.pk for c in resp.context['contratos']] == [cenario['ca'].pk]
        assert 'CTR-BETA' not in resp.content.decode()
        # aviso de que há outro cadastro a confirmar (sem nomear a outra imobiliária)
        assert resp.context['tem_cadastros_para_vincular'] is True
        assert 'Imobiliaria Beta' not in resp.content.decode()

    def test_bug35_vinculo_verificado_agrega_contratos_das_duas_imobiliarias(self, client, cenario):
        _verificar(cenario)
        resp = client.get(reverse('portal_comprador:meus_contratos'))
        assert {c.pk for c in resp.context['contratos']} == {cenario['ca'].pk, cenario['cb'].pk}
        html = resp.content.decode()
        for txt in ('Imobiliaria Alfa', 'Imobiliaria Beta', 'CTR-ALFA', 'CTR-BETA',
                    'Imobiliária', 'Contrato', 'Imóvel', 'Situação'):
            assert txt in html

    def test_filtro_por_imobiliaria(self, client, cenario):
        _verificar(cenario)
        url = reverse('portal_comprador:meus_contratos')
        resp = client.get(url, {'imobiliaria': cenario['beta'].pk})
        assert [c.pk for c in resp.context['contratos']] == [cenario['cb'].pk]
        # imobiliária fora da conta é ignorada (mostra todos, sem erro)
        outra = ImobiliariaFactory()
        ContratoFactory(imovel__imobiliaria=outra)
        resp = client.get(url, {'imobiliaria': outra.pk})
        assert resp.context['imobiliaria_id'] is None
        assert {c.pk for c in resp.context['contratos']} == {cenario['ca'].pk, cenario['cb'].pk}
        resp = client.get(url, {'imobiliaria': 'x'})
        assert resp.status_code == 200

    def test_imobiliaria_em_cada_boleto_e_comprovante(self, client, cenario):
        _verificar(cenario)
        html = client.get(reverse('portal_comprador:meus_boletos')).content.decode()
        assert 'Imobiliaria Alfa' in html and 'Imobiliaria Beta' in html
        ComprovantePagamentoUpload.objects.create(
            parcela=cenario['pb'], acesso_comprador=cenario['acesso'],
            comprovante=SimpleUploadedFile('c.pdf', b'%PDF'), valor_informado=10,
            data_pagamento_informada=timezone.localdate())
        HistoricoPagamentoFactory(parcela=cenario['pa'])
        html = client.get(reverse('portal_comprador:historico_unificado')).content.decode()
        assert 'CTR-BETA · Imobiliaria Beta' in html
        assert 'CTR-ALFA · Imobiliaria Alfa' in html
        html = client.get(reverse('portal_comprador:upload_comprovante',
                                  args=[cenario['pb'].pk])).content.decode()
        assert 'Imobiliaria Beta' in html
        dados = client.get(reverse('portal_comprador:api_portal_boletos')).json()
        assert {b['contrato']['imobiliaria'] for b in dados['boletos']} == {
            'Imobiliaria Alfa', 'Imobiliaria Beta'}

    def test_documento_alterado_depois_tira_o_cadastro_do_portal(self, client, cenario):
        _verificar(cenario)
        cenario['b'].cpf = '999.888.777-66'
        cenario['b'].save()
        resp = client.get(reverse('portal_comprador:meus_contratos'))
        assert [c.pk for c in resp.context['contratos']] == [cenario['ca'].pk]

    def test_conta_desativada_nao_ve_nada(self, cenario):
        _verificar(cenario)
        cenario['acesso'].ativo = False
        cenario['acesso'].save()
        assert svc.cadastros_da_conta(cenario['acesso']) == []

    def test_cadastros_administrativos_nao_mudam(self, client, cenario):
        antes = {k: (cenario[k].nome, cenario[k].email, cenario[k].celular) for k in ('a', 'b')}
        _verificar(cenario)
        client.get(reverse('portal_comprador:meus_contratos'))
        for k in ('a', 'b'):
            cenario[k].refresh_from_db()
            assert (cenario[k].nome, cenario[k].email, cenario[k].celular) == antes[k]
        # "Meus dados" continua editando só o cadastro da conta
        resp = client.get(reverse('portal_comprador:meus_dados'))
        assert resp.context['form'].instance.pk == cenario['a'].pk


# =============================================================================
# Testes negativos por view: sem vínculo verificado, nada da Beta
# =============================================================================

STATUS_SEM_ACESSO = [None, V.STATUS_AGUARDANDO_CODIGO, V.STATUS_AGUARDANDO_IMOBILIARIA,
                     V.STATUS_RECUSADO, V.STATUS_REVOGADO]


def _rotas_contrato_e_parcela(c):
    cb, pb = c['cb'], c['pb']
    return {
        'detalhe_contrato': ('get', reverse('portal_comprador:detalhe_contrato', args=[cb.pk])),
        'api_parcelas': ('get', reverse('portal_comprador:api_parcelas_contrato', args=[cb.pk])),
        'simulador': ('get', reverse('portal_comprador:simulador_antecipacao', args=[cb.pk])),
        'timeline': ('get', reverse('portal_comprador:portal_timeline', args=[cb.pk])),
        'timeline_pdf': ('get', reverse('portal_comprador:portal_timeline_pdf', args=[cb.pk])),
        'download_boleto': ('get', reverse('portal_comprador:download_boleto', args=[pb.pk])),
        'visualizar_boleto': ('get', reverse('portal_comprador:visualizar_boleto', args=[pb.pk])),
        'api_segunda_via': ('post', reverse('portal_comprador:api_portal_segunda_via', args=[pb.pk])),
        'linha_digitavel': ('get', reverse('portal_comprador:api_portal_linha_digitavel', args=[pb.pk])),
        'upload_comprovante': ('get', reverse('portal_comprador:upload_comprovante', args=[pb.pk])),
    }


@pytest.mark.parametrize('status', STATUS_SEM_ACESSO)
class TestSemVerificacaoNaoAbreAcesso:
    def _preparar(self, cenario, status):
        if status:
            _vinculo(cenario, status)

    @pytest.mark.parametrize('rota', [
        'detalhe_contrato', 'api_parcelas', 'simulador', 'timeline', 'timeline_pdf',
        'download_boleto', 'visualizar_boleto', 'api_segunda_via', 'linha_digitavel',
        'upload_comprovante',
    ])
    def test_rota_da_beta_responde_404(self, client, cenario, status, rota):
        self._preparar(cenario, status)
        metodo, url = _rotas_contrato_e_parcela(cenario)[rota]
        resp = getattr(client, metodo)(url)
        assert resp.status_code == 404

    def test_download_segunda_via_nao_gera(self, client, cenario, status, monkeypatch):
        self._preparar(cenario, status)
        chamado = []
        from financeiro.services import boleto_service
        monkeypatch.setattr(boleto_service.BoletoService, 'gerar_segunda_via',
                            lambda *a, **k: chamado.append(1) or {'sucesso': True, 'pdf_content': b'%PDF'})
        resp = client.post(reverse('portal_comprador:download_segunda_via', args=[cenario['pb'].pk]))
        assert resp.status_code == 302 and not chamado

    def test_upload_post_nao_grava(self, client, cenario, status):
        self._preparar(cenario, status)
        resp = client.post(
            reverse('portal_comprador:upload_comprovante', args=[cenario['pb'].pk]),
            {'valor_informado': '10', 'data_pagamento_informada': timezone.localdate().isoformat(),
             'forma_pagamento': 'PIX', 'comprovante': SimpleUploadedFile('c.pdf', b'%PDF-1.4')})
        assert resp.status_code == 404
        assert not ComprovantePagamentoUpload.objects.filter(parcela=cenario['pb']).exists()

    def test_listas_nao_incluem_a_beta(self, client, cenario, status):
        self._preparar(cenario, status)
        ComprovantePagamentoUpload.objects.create(
            parcela=cenario['pb'], comprovante=SimpleUploadedFile('c.pdf', b'%PDF'),
            valor_informado=10, data_pagamento_informada=timezone.localdate())
        HistoricoPagamentoFactory(parcela=cenario['pb'])
        for nome in ('dashboard', 'meus_contratos', 'meus_boletos', 'historico_unificado'):
            html = client.get(reverse(f'portal_comprador:{nome}')).content.decode()
            assert 'CTR-BETA' not in html, nome
            assert 'Imobiliaria Beta' not in html, nome
        resp = client.get(reverse('portal_comprador:meus_boletos'), {'contrato': cenario['cb'].pk})
        assert cenario['pb'].pk not in [p.pk for p in resp.context['parcelas']]
        for nome in ('api_portal_vencimentos', 'api_portal_boletos'):
            dados = client.get(reverse(f'portal_comprador:{nome}'),
                               {'contrato': cenario['cb'].pk}).json()
            assert dados['total'] == 0, nome
        resumo = client.get(reverse('portal_comprador:api_resumo_financeiro')).json()['resumo']
        assert resumo['total'] == cenario['ca'].parcelas.count()


class TestComVerificacaoAbreAcesso:
    # D39: o simulador está desativado (404 para todos); fica fora desta lista.
    @pytest.mark.parametrize('rota', [
        'detalhe_contrato', 'api_parcelas', 'timeline', 'timeline_pdf',
        'download_boleto', 'visualizar_boleto', 'api_segunda_via', 'linha_digitavel',
        'upload_comprovante',
    ])
    def test_rota_da_beta_abre(self, client, cenario, rota):
        _verificar(cenario)
        metodo, url = _rotas_contrato_e_parcela(cenario)[rota]
        resp = getattr(client, metodo)(url)
        assert resp.status_code == 200, rota

    def test_timeline_pdf_usa_o_cadastro_do_contrato(self, client, cenario):
        _verificar(cenario)
        resp = client.get(reverse('portal_comprador:portal_timeline_pdf', args=[cenario['cb'].pk]))
        assert resp['Content-Type'] == 'application/pdf'


# =============================================================================
# Verificação por código (contato do cadastro da outra imobiliária)
# =============================================================================

def _solicitar(client, c, canal='EMAIL', comprador=None):
    return client.post(reverse('portal_comprador:solicitar_vinculo'), {
        'cadastro': _token(c['acesso'], (comprador or c['b']).pk), 'canal': canal})


def _codigo_do_email():
    return re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)


class TestCodigo:
    def test_codigo_vai_para_o_email_do_cadastro_da_beta(self, client, cenario):
        resp = _solicitar(client, cenario)
        assert resp.status_code == 302
        assert mail.outbox[-1].to == ['joao.beta@exemplo.com']
        v = V.objects.get(acesso=cenario['acesso'], comprador=cenario['b'])
        assert v.status == V.STATUS_AGUARDANDO_CODIGO
        assert v.destino_mascarado == 'jo***@exemplo.com'
        codigo = _codigo_do_email()
        assert codigo not in v.codigo_hash
        # ainda não verificado: nada da Beta
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]
        client.post(reverse('portal_comprador:confirmar_vinculo', args=[v.pk]), {'codigo': codigo})
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO
        assert v.metodo == V.METODO_CODIGO_EMAIL
        assert v.verificado_em and v.solicitado_por == cenario['acesso'].usuario
        assert set(svc.cadastros_da_conta(cenario['acesso'])) == {cenario['a'].pk, cenario['b'].pk}

    @override_settings(TEST_MODE=True, TEST_RECIPIENT_EMAIL='teste@exemplo.com')
    def test_modo_de_teste_redireciona_o_codigo(self, client, cenario):
        _solicitar(client, cenario)
        assert mail.outbox[-1].to == ['teste@exemplo.com']

    @override_settings(TEST_MODE=True, TEST_RECIPIENT_EMAIL='')
    def test_modo_de_teste_sem_destinatario_bloqueia(self, client, cenario):
        _solicitar(client, cenario)
        assert not mail.outbox
        v = V.objects.get(comprador=cenario['b'])
        assert v.codigo_hash == '' and v.status == V.STATUS_AGUARDANDO_CODIGO

    def test_whatsapp_usa_o_celular_do_cadastro_da_beta(self, client, cenario, monkeypatch):
        enviados = []
        from notificacoes import services
        monkeypatch.setattr(services.ServicoWhatsApp, 'enviar',
                            staticmethod(lambda dest, msg: enviados.append((dest, msg)) or True))
        _solicitar(client, cenario, canal='WHATSAPP')
        assert enviados[0][0] == '(31) 97777-2222'

    def test_tentativas_limitadas(self, client, cenario):
        _solicitar(client, cenario)
        codigo = _codigo_do_email()
        errado = '000000' if codigo != '000000' else '111111'
        v = V.objects.get(comprador=cenario['b'])
        url = reverse('portal_comprador:confirmar_vinculo', args=[v.pk])
        for _ in range(svc.CODIGO_MAX_TENTATIVAS):
            cache.clear()
            client.post(url, {'codigo': errado})
        v.refresh_from_db()
        assert v.tentativas == svc.CODIGO_MAX_TENTATIVAS and v.codigo_hash == ''
        cache.clear()
        client.post(url, {'codigo': codigo})
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_CODIGO

    def test_codigo_expira(self, client, cenario):
        _solicitar(client, cenario)
        codigo = _codigo_do_email()
        v = V.objects.get(comprador=cenario['b'])
        V.objects.filter(pk=v.pk).update(codigo_expira_em=timezone.now() - timedelta(seconds=1))
        client.post(reverse('portal_comprador:confirmar_vinculo', args=[v.pk]), {'codigo': codigo})
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_CODIGO

    def test_reenvio_tem_intervalo_e_limite(self, client, cenario):
        _solicitar(client, cenario)
        _solicitar(client, cenario)
        assert len(mail.outbox) == 1
        for _ in range(svc.ENVIO_MAX_POR_VINCULO + 2):
            V.objects.filter(comprador=cenario['b']).update(ultimo_envio_em=timezone.now() - timedelta(minutes=5))
            cache.clear()
            _solicitar(client, cenario)
        assert len(mail.outbox) == svc.ENVIO_MAX_POR_VINCULO

    def test_cpf_diferente_nao_vira_candidato(self, client, cenario):
        outro = CompradorFactory(cpf='555.666.777-88', email='outro@exemplo.com')
        _solicitar(client, cenario, comprador=outro)
        assert not V.objects.filter(comprador=outro).exists()
        assert not mail.outbox

    def test_token_de_outra_conta_404(self, client, cenario):
        outra = AcessoComprador.objects.create(email_verificado=True, comprador=CompradorFactory(), usuario=UserFactory())
        resp = client.post(reverse('portal_comprador:solicitar_vinculo'),
                           {'cadastro': _token(outra, cenario['b'].pk), 'canal': 'EMAIL'})
        assert resp.status_code == 404
        resp = client.post(reverse('portal_comprador:solicitar_vinculo'),
                           {'cadastro': 'adulterado', 'canal': 'EMAIL'})
        assert resp.status_code == 404

    def test_confirmar_vinculo_de_outra_conta_404(self, client, cenario):
        outra = AcessoComprador.objects.create(email_verificado=True, comprador=CompradorFactory(), usuario=UserFactory())
        v = V.objects.create(acesso=outra, comprador=CompradorFactory(),
                             status=V.STATUS_AGUARDANDO_CODIGO)
        resp = client.post(reverse('portal_comprador:confirmar_vinculo', args=[v.pk]), {'codigo': '1'})
        assert resp.status_code == 404
        resp = client.post(reverse('portal_comprador:revogar_vinculo', args=[v.pk]))
        assert resp.status_code == 404

    def test_tela_de_cadastros_mascara_contatos_e_nao_nomeia_a_beta(self, client, cenario):
        html = client.get(reverse('portal_comprador:meus_cadastros')).content.decode()
        assert 'jo***@exemplo.com' in html and '(31) 9****-2222' in html
        assert 'joao.beta@exemplo.com' not in html
        assert 'Imobiliaria Beta' not in html and 'Joao Beta' not in html
        assert CPF not in html


# =============================================================================
# Divergência: validação pela imobiliária do cadastro
# =============================================================================

class TestValidacaoPelaImobiliaria:
    def _pedir(self, client, cenario):
        _solicitar(client, cenario, canal='IMOBILIARIA')
        return V.objects.get(comprador=cenario['b'])

    def test_sem_contatos_so_resta_a_imobiliaria(self, client, cenario):
        cenario['b'].email = ''
        cenario['b'].celular = ''
        cenario['b'].telefone = ''
        cenario['b'].save()
        _solicitar(client, cenario, canal='EMAIL')
        assert not V.objects.filter(comprador=cenario['b']).exists()
        v = self._pedir(client, cenario)
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]

    def test_beta_confirma_e_registra_quem(self, client, cenario):
        v = self._pedir(client, cenario)
        gestor = _gestor(cenario['beta'])
        client.force_login(gestor)
        html = client.get(reverse('portal_gestao:vinculos')).content.decode()
        assert 'Joao Beta' in html
        # nada da conta de origem (Alfa) aparece para a Beta
        for txt in ('Joao Alfa', 'Imobiliaria Alfa', 'joao.alfa@exemplo.com', 'CTR-ALFA', CPF):
            assert txt not in html
        client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, 'confirmar']))
        v.refresh_from_db()
        assert v.status == V.STATUS_VERIFICADO and v.metodo == V.METODO_IMOBILIARIA
        assert v.decidido_por == gestor and v.decidido_em

    def test_beta_recusa(self, client, cenario):
        v = self._pedir(client, cenario)
        client.force_login(_gestor(cenario['beta']))
        client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, 'recusar']),
                    {'motivo': 'Comprador não reconheceu o pedido'})
        v.refresh_from_db()
        assert v.status == V.STATUS_RECUSADO and v.motivo_decisao
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]

    def test_alfa_nao_ve_nem_decide_vinculo_do_cadastro_da_beta(self, client, cenario):
        v = self._pedir(client, cenario)
        client.force_login(_gestor(cenario['alfa']))
        resp = client.get(reverse('portal_gestao:vinculos'), {'situacao': 'todos'})
        assert resp.status_code == 200
        assert resp.context['vinculos'] == []
        assert 'Joao Beta' not in resp.content.decode()
        resp = client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, 'confirmar']))
        assert resp.status_code == 404
        v.refresh_from_db()
        assert v.status == V.STATUS_AGUARDANDO_IMOBILIARIA

    def test_atalho_na_lista_de_compradores_so_para_administrador(self, client, cenario):
        url = reverse('portal_gestao:vinculos')
        client.force_login(_gestor(cenario['beta']))
        assert url in client.get(reverse('core:listar_compradores')).content.decode()
        client.force_login(_gestor(cenario['beta'], admin=False))
        assert url not in client.get(reverse('core:listar_compradores')).content.decode()

    def test_usuario_comum_e_comprador_nao_acessam_a_gestao(self, client, cenario):
        v = self._pedir(client, cenario)
        resp = client.get(reverse('portal_gestao:vinculos'))
        assert resp.status_code in (302, 403, 404)
        client.force_login(_gestor(cenario['beta'], admin=False))
        assert client.get(reverse('portal_gestao:vinculos')).status_code == 404
        resp = client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, 'confirmar']))
        assert resp.status_code == 404


# =============================================================================
# Revogação
# =============================================================================

class TestRevogacao:
    def test_comprador_revoga(self, client, cenario):
        v = _verificar(cenario)
        # a tela envia a situação que mostrava (revisão D34, item 13a)
        client.post(reverse('portal_comprador:revogar_vinculo', args=[v.pk]),
                    {'situacao': V.STATUS_VERIFICADO})
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO and v.revogado_por == cenario['acesso'].usuario
        resp = client.get(reverse('portal_comprador:detalhe_contrato', args=[cenario['cb'].pk]))
        assert resp.status_code == 404
        # pode pedir de novo (novo registro; o histórico fica)
        _solicitar(client, cenario)
        assert V.objects.filter(comprador=cenario['b']).count() == 2

    def test_beta_revoga(self, client, cenario):
        v = _verificar(cenario)
        gestor = _gestor(cenario['beta'])
        client.force_login(gestor)
        client.post(reverse('portal_gestao:decidir_vinculo', args=[v.pk, 'revogar']),
                    {'motivo': 'Pedido do comprador'})
        v.refresh_from_db()
        assert v.status == V.STATUS_REVOGADO and v.revogado_por == gestor
        assert svc.cadastros_da_conta(cenario['acesso']) == [cenario['a'].pk]

    def test_um_cadastro_so_fica_ativo_em_uma_conta(self, cenario):
        _verificar(cenario)
        from django.db import IntegrityError, transaction
        outra = AcessoComprador.objects.create(email_verificado=True, comprador=CompradorFactory(), usuario=UserFactory())
        with pytest.raises(IntegrityError), transaction.atomic():
            V.objects.create(acesso=outra, comprador=cenario['b'], status=V.STATUS_AGUARDANDO_CODIGO)


# =============================================================================
# Lado administrativo: a Alfa não vê a Beta pelo agrupamento
# =============================================================================

class TestIsolamentoAdministrativo:
    def test_alfa_nao_lista_contrato_nem_cadastro_da_beta(self, client, cenario):
        _verificar(cenario)
        client.force_login(_gestor(cenario['alfa']))
        html = client.get(reverse('contratos:listar')).content.decode()
        assert 'CTR-BETA' not in html
        resp = client.get(reverse('core:api_comprador_detalhe', args=[cenario['b'].pk]))
        assert resp.status_code == 404
        resp = client.get(reverse('core:api_compradores'), {'search': 'Joao'})
        assert 'Joao Beta' not in resp.content.decode()
        resp = client.get(reverse('portal_gestao:vinculos'), {'situacao': 'todos'})
        assert resp.context['vinculos'] == []


# =============================================================================
# Primeiro acesso com CPF repetido
# =============================================================================

class TestAutoCadastroCpfRepetido:
    def test_conta_criada_com_o_cadastro_cujo_email_confere(self, client):
        cpf = '529.982.247-25'  # dígitos verificadores válidos (o cadastro os confere)
        a = CompradorFactory(cpf=cpf, email='primeiro@exemplo.com')
        b = CompradorFactory(cpf=cpf, email='segundo@exemplo.com')
        resp = client.post(reverse('portal_comprador:auto_cadastro'), {
            'documento': cpf, 'email': 'segundo@exemplo.com',
            'senha': 'Senha#Forte123', 'confirmar_senha': 'Senha#Forte123'})
        assert resp.status_code == 302
        acesso = AcessoComprador.objects.get()
        assert acesso.comprador == b
        # a confirmação vai para o e-mail do cadastro escolhido
        assert [m.to for m in mail.outbox] == [['segundo@exemplo.com']]
        # confirmada a conta, ela vê só o cadastro escolhido: o outro não entra sozinho
        assert svc.cadastros_da_conta(acesso) == []
        acesso.email_verificado = True
        acesso.save(update_fields=['email_verificado'])
        assert svc.cadastros_da_conta(acesso) == [b.pk]
        assert a.pk not in svc.cadastros_da_conta(acesso)
